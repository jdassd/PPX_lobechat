"""Resume only operations that record a completed input-to-output mapping."""
from __future__ import annotations

import hashlib
import os
from collections import Counter, defaultdict, deque
from dataclasses import dataclass
from pathlib import Path

from api.core.conversion_inputs import conversion_targets, pin_conversion_retry
from api.core.conversion_warnings import conversion_review, conversion_review_message, conversion_warnings
from api.core.export_resume import (
    EXPORT_METHODS,
    MAPPED_EXPORTS,
    PART_METHODS,
    export_issue,
    mapped_versions,
    merge_publications,
    part_retry,
    single_export_issue,
    uncertain_publication,
)
from api.core.input_origins import path_identity
from api.core.markdown_assets import images_changed
from api.core.outputs import output_asset
from api.core.workflow_bindings import BINDING, resolve, walk_bindings
from api.operations import OPERATIONS, enrich_result
from api.utils import format_bytes

_PLANS = {'file_batch_copy', 'file_batch_delete', 'file_batch_rename', 'file_auto_classify', 'image_batch_rename'}
CHECK_BEFORE_REPLAY = _PLANS | EXPORT_METHODS | {'file_decompress', 'file_compress', 'document_index_build'}
_PAGES = {'pdf_convert_to_images', 'pdf_convert_to_scan'}
_FILES = {'image_format_convert', 'image_add_watermark', 'image_rotate_flip', 'word_batch_replace',
          'format_center_convert', 'pdf_caj_to_pdf', *_PAGES, *PART_METHODS}
_DONE = {'success', 'skipped'}
_PLAN_STATES = _DONE | {'pending', 'running', 'failed', 'canceled', 'interrupted'}


def _path(item):
    return str((item.get('path') if isinstance(item, dict) else item) or '')


def _outputs(item):
    return item.get('outputs') or item.get('outputAssets') or []


def directory_signature():
    return hashlib.sha256(os.fsencode(os.path.normcase(os.path.realpath(os.curdir)))).hexdigest()


def relative_workdir(method, args):
    """Relative file parameters must not silently select different files after a restart."""
    descriptor = OPERATIONS.get(method)
    fields = descriptor.fields if descriptor else ()
    keys = {field['name'] for field in fields
            if field['type'] in {'file', 'files', 'directory', 'directories', 'paths', 'tables'}}
    if method == 'format_center_convert':
        keys.add('fileList')
    for key in keys:
        value = args.get(key)
        for entry in (value if isinstance(value, list) else (value,)):
            path = _path(entry)
            if path and not Path(path).is_absolute():
                return directory_signature()
    return None


def saved_result(method, result):
    """Upgrade old output fields without changing the original history record."""
    if not isinstance(result, dict):
        raise ValueError('旧步骤缺少有效的结果记录，请重新运行工作流')
    items = result.get('itemResults') or []
    if not isinstance(items, list) or not all(isinstance(item, dict) for item in items):
        raise ValueError('旧步骤的逐项结果格式不正确')
    if result.get('itemResults') is None:
        result = {**result, 'itemResults': []}
    if result.get('dryRun'):
        return {**result, 'outputAssets': [], 'outputPaths': []}
    assets = result.get('outputAssets') or []
    if not isinstance(assets, list) or any(not isinstance(item, (dict, str)) or not _path(item) for item in assets):
        raise ValueError('旧步骤的输出记录格式不正确')
    if any(isinstance(item, str) for item in assets):
        assets = [output_asset(item) if isinstance(item, str) else item for item in assets]
        result = {**result, 'outputAssets': assets}
    if 'outputAssets' in result and result['outputAssets'] is None:
        result = {**result, 'outputAssets': []}
    if result.get('outputPaths') and not isinstance(result['outputPaths'], list):
        raise ValueError('旧步骤的结果路径格式不正确')
    paths = result.get('outputPaths') or (result.get('files') if method in _FILES else [])
    if not result.get('outputAssets') and paths:
        if not isinstance(paths, list):
            raise ValueError('旧步骤的结果路径格式不正确')
        assets = [output_asset(path) for path in paths]
        return {**result, 'outputAssets': assets, 'outputPaths': paths}
    if 'outputAssets' not in result or 'outputPaths' not in result:
        enriched = enrich_result(method, result)
        if enriched.get('outputAssets'):
            return enriched
    return result


def outputs_missing(result):
    """An existing path alone is insufficient when its published version is known."""
    if result.get('dryRun'):
        return False
    paths, versions, images = {}, {}, {}

    def register(asset):
        raw = _path(asset)
        paths[raw] = isinstance(asset, dict) and asset.get('kind') == 'directory'
        if isinstance(asset, dict) and asset.get('modified') is not None:
            versions.setdefault(raw, (asset.get('size'), asset['modified']))
        if isinstance(asset, dict) and asset.get('markdownImageSignature'):
            images[raw] = asset['markdownImageSignature']

    for asset in result.get('outputAssets') or []:
        register(asset)
    for item in result.get('itemResults') or []:
        if item.get('status') == 'success':
            for asset in _outputs(item):
                register(asset)
    for path in result.get('outputPaths') or []:
        paths[_path(path)] = False
    for raw, directory in paths.items():
        if not raw:
            return True
        current = output_asset(raw)
        if not current['exists'] or (current['kind'] == 'directory') != directory:
            return True
        if not directory and current['size'] is None:
            return True
        if raw in versions and versions[raw] != (current['size'], current.get('modified')):
            return True
        if raw in images and images_changed(Path(raw), images[raw]):
            return True
    return False


def interrupted_result(result, child, message, *, canceled=False):
    """A canceled worker may have published several complete items before exiting."""
    value = dict(result) if isinstance(result, dict) else {}
    value.update(code=-1, success=False, partial=False, msg=message,
                 errorCode='CANCELED' if canceled else 'OPERATION_FAILED')
    if child:
        value['inputItems'] = value.get('inputItems') or child.input_items
        value['itemResults'] = value.get('itemResults') or child.item_results
        if getattr(child, 'input_moment', None):
            value.setdefault('moment', child.input_moment)
        merge_publications(value, child.outputs)
    return value


def _rows(result):
    """Use occurrence order for duplicate file selections. Do not key a batch by path alone."""
    rows = [dict(item) for item in result.get('itemResults') or []
            if isinstance(item, dict) and isinstance(item.get('input'), str) and item['input']]
    successes = [row for row in rows if row.get('status') == 'success']
    assets = result.get('outputAssets') or []
    # Old one-file-per-input records sometimes stored assets only at the top level.
    if len(assets) == len(successes) and all(
            not _outputs(row) or list(map(_path, _outputs(row))) == [_path(asset)]
            for row, asset in zip(successes, assets, strict=False)):
        for row, asset in zip(successes, assets, strict=False):
            if not _outputs(row):
                row['outputs'] = [asset]
    indexed = defaultdict(deque)
    for row in rows:
        indexed[row['input']].append(row)
    return indexed


def _input_manifest(previous):
    """Some historical retries saved the last subset beside all completed rows."""
    paths = previous.get('inputItems') or []
    rows = previous.get('itemResults') or []
    if (not isinstance(paths, list) or not paths or not all(isinstance(path, str) and path for path in paths)
            or not isinstance(rows, list) or len(rows) <= len(paths)):
        return paths
    recorded = [row for row in rows if isinstance(row, dict) and isinstance(row.get('input'), str) and row['input']]
    order = [row['input'] for row in recorded]
    selected = set(paths)
    if (selected.issubset(order) and len(set(order)) == len(order)
            and all(row.get('status') in ('success', 'skipped') for row in recorded if row['input'] not in selected)):
        return order
    return paths


def _page_export(method, args):
    return method == 'pdf_convert_to_images' or (method == 'pdf_convert_to_scan' and args.get('outputType') != 'pdf')


def _page_retry_version(args, previous, *, inspect=False):
    """Only combine pages whose completed rows came from the same PDF version."""
    rows = previous.get('itemResults') or []
    completed = [row for row in rows if row.get('status') == 'success']
    if not completed:
        return None
    message = (f'已完成 {len(completed)} 页，无法核对原 PDF 的版本或页码清单。'
               '请核对已生成的图片，重新选择源文件并另存到新目录')
    paths = _input_manifest(previous)
    if (previous.get('_dependencyRerun') or not isinstance(paths, list) or not paths
            or not isinstance(args.get('filePath'), str) or not args['filePath']):
        raise ValueError(message)
    source = Path(args['filePath']).expanduser()
    manifest = set()
    for path in paths:
        prefix, marker, number = path.rpartition('#page=') if isinstance(path, str) else ('', '', '')
        if (not marker or not prefix or Path(prefix) != source or not number.isdecimal()
                or number.startswith('0') or path in manifest):
            raise ValueError(message)
        manifest.add(path)
    if (len({row.get('input') for row in rows}) != len(rows)
            or any(row.get('input') not in manifest for row in rows)):
        raise ValueError(message)
    signature = completed[0].get('sourceSignature')
    if (not isinstance(signature, str) or not signature or any(row.get('sourceSignature') != signature for row in completed)
            or (args.get('sourceSignature') and args['sourceSignature'] != signature)):
        raise ValueError(message)
    if inspect:
        try:
            info = source.stat()
        except OSError as exc:
            raise ValueError(message) from exc
        if f'{info.st_size}:{info.st_mtime_ns}' != signature:
            raise ValueError(f'已完成 {len(completed)} 页，源 PDF 已改变，请核对后另存到新目录')
    return signature


def _index_retry_files(args, previous):
    """An index build has no file outputs. Its explicit failures are the only retry manifest."""
    if previous.get('_dependencyRerun'):
        raise ValueError('前序文件清单已变化，请先核对需要建立索引的文件')
    if args.get('directories') or args.get('prune') or args.get('rebuild') or previous.get('pruned'):
        raise ValueError('索引包含目录扫描、失效记录清理或重建，请返回文档索引核对范围后重新执行')
    originals = args.get('files')
    if isinstance(originals, str):
        originals = [originals]
    if not isinstance(originals, (list, tuple)) or not originals:
        raise ValueError('缺少原始索引文件清单，请重新选择文件')
    selected = {}
    for item in originals:
        key = path_identity(item.get('path') if isinstance(item, dict) else item)
        if key:
            # Indexing de-duplicates candidate paths before extracting content.
            selected.setdefault(key, item)
    failures = previous.get('failures') or previous.get('failed')
    if not isinstance(failures, list) or not failures:
        raise ValueError('上次索引没有可核对的失败文件记录，请重新选择文件')
    failed = set()
    for failure in failures:
        if isinstance(failure, dict):
            key = path_identity(failure.get('input') or failure.get('path'))
            if failure.get('path') and key != path_identity(failure['path']):
                raise ValueError('索引失败记录的文件路径不一致，请重新核对')
        else:
            key = path_identity(failure)
        if not key or key not in selected:
            raise ValueError('无法将全部索引失败项对应到原选文件，请重新核对')
        failed.add(key)
    return [item for key, item in selected.items() if key in failed]


def _archive_issue(args, previous, *, inspect_sources):
    if previous.get('_dependencyRerun'):
        if previous.get('_generatedReport') and not args.get('fingerprint'):
            return ''
        return '上游文件清单已变化，请返回文件压缩重新预览归档成员'
    # pack_files validates a supplied fingerprint against the actual member
    # list and destination before writing. A changed selection fails.
    if args.get('fingerprint'):
        return ''
    items = args.get('items')
    if not isinstance(items, list) or not items:
        return '归档任务缺少原始文件清单，请重新预览'
    for item in items:
        directory = isinstance(item, dict) and (
            item.get('kind') in ('directory', 'folder', 'dir') or item.get('type') in ('directory', 'folder', 'dir')
            or item.get('directory') is True or item.get('isDirectory') is True
        )
        if directory:
            return '旧归档任务包含目录，无法核对原有成员，请返回文件压缩重新预览'
        if inspect_sources:
            # Task lists must not stat thousands of source files on every poll.
            # A path without a recorded type can be verified at actual retry time.
            raw = item.get('path') if isinstance(item, dict) else item
            try:
                regular = isinstance(raw, str) and bool(raw) and Path(raw).expanduser().is_file()
            except (OSError, RuntimeError, ValueError):
                regular = False
            if not regular:
                return '归档来源含目录或无法确认为普通文件，请返回文件压缩重新预览'
    return ''


def replay_issue(method, args, previous, status, *, inspect_sources=False):
    """Decide whether replay can be bounded to the previously approved work."""
    if method not in CHECK_BEFORE_REPLAY:
        return ''
    args = args if isinstance(args, dict) else {}
    previous = previous if isinstance(previous, dict) else {}
    if method in EXPORT_METHODS:
        try:
            rows = (row for group in _rows(previous).values() for row in group) if method in MAPPED_EXPORTS else ()
            reason = export_issue(method, args, previous, status, inspect=inspect_sources, mapped_rows=rows)
            if not reason and _page_export(method, args) and not (args.get('dryRun') or previous.get('dryRun')):
                try:
                    _page_retry_version(args, previous, inspect=inspect_sources)
                except ValueError as exc:
                    return str(exc)
            return reason
        except (AttributeError, KeyError, TypeError, ValueError):
            return '旧记录中的输出清单不完整，请核对目录后只处理剩余文件'
    if method == 'document_index_build':
        try:
            _index_retry_files(args, previous)
        except ValueError as exc:
            return str(exc)
        return ''
    if args.get('dryRun') is True or (previous.get('dryRun') is True and not previous.get('_dependencyRerun')):
        return ''
    if method == 'file_compress':
        return single_export_issue(previous, status) or _archive_issue(args, previous, inspect_sources=inspect_sources)
    inputs = _input_manifest(previous)
    items = previous.get('itemResults') or []
    published = set()
    for key in ('outputAssets', 'outputPaths', 'outputs', 'files', 'folders'):
        assets = previous.get(key) or []
        if not isinstance(assets, list):
            return '旧记录中的输出清单格式不完整，请先重新预览'
        published.update(_path(asset) for asset in assets if _path(asset))
    if ('startedAt' in previous and previous['startedAt'] is None and not inputs and not items
            and not published and status in {'canceled', 'interrupted'} and not previous.get('previewRows')
            and not previous.get('partial') and previous.get('errorCode') in (None, '', 'CANCELED')):
        return ''  # No work was dispatched before cancellation or shutdown.
    if method == 'file_decompress':
        preview = previous.get('previewRows') or []
        if not isinstance(items, list) or not isinstance(preview, list):
            return '上次解压记录不完整，请重新预览后再执行'
        completed = any(not isinstance(row, dict) or row.get('status') in ('success', 'done') or _outputs(row)
                        for row in [*items, *preview])
        if (completed or published or previous.get('_dependencyRerun') or status in {'partial', 'interrupted', 'canceled'}
                or previous.get('partial') or previous.get('errorCode') in {'CANCELED', 'INTERRUPTED', 'WORKER_FAILED'}):
            return '上次解压已有输出或无法核对已提交的条目，请返回解压工具重新预览并选择剩余内容'
        return ''
    if method == 'image_batch_rename' and 'dryRun' not in args and not (published or inputs or items):
        return ''  # Image rename defaults to a read-only preview.
    if uncertain_publication(previous, status, per_item=True):
        return '操作异常中断，逐项记录可能不完整。请核对文件和操作历史，重新预览剩余项目'
    if previous.get('_dependencyRerun'):
        return '前序结果已变化，不能按旧清单重新操作目录，请核对文件后重新预览'
    if not isinstance(inputs, list) or not inputs or not all(isinstance(path, str) and path for path in inputs):
        return '上次操作没有可核对的原始文件清单，请重新预览后再执行，避免处理后来新增的文件'
    if not isinstance(items, list) or not all(isinstance(row, dict) and isinstance(row.get('input'), str)
                                             and row['input'] and isinstance(_outputs(row), list) for row in items):
        return '旧记录缺少逐项处理结果，请核对原文件并重新预览'
    successes = [row for row in items if row.get('status') == 'success']
    confirmed = {_path(asset) for row in successes for asset in _outputs(row)}
    manifest = set(inputs)
    if (len(manifest) != len(inputs) or len({row['input'] for row in items}) != len(items)
            or any(row['input'] not in manifest for row in items)
            or any(not isinstance(row.get('status'), str) or row['status'] not in _PLAN_STATES for row in items)
            or any(not _outputs(row) for row in successes)
            or published - confirmed or any(_outputs(row) for row in items if row.get('status') != 'success')
            or (status == 'partial' and not successes)
            or '' in confirmed):
        return '上次操作的输出与完成记录无法一一对应，请核对已生成的文件后重新预览'
    if not items and (previous.get('copied') or previous.get('deleted') or previous.get('renamed')
                      or previous.get('operations') or previous.get('transactionId')):
        return '旧记录中已有完成项，但缺少对应的输入文件，请重新预览'
    return ''


def publish_step_rows(context, offset, step_id, result, status='running'):
    """Replace this step's live slice; retries must not append a second copy of it."""
    if context is None:
        return
    paths = result.get('inputItems') or []
    rows = result.get('itemResults') or []
    if not paths and not rows and len(context.input_items) == offset[0]:
        return
    if not paths:
        paths = [row['input'] for row in rows if row.get('input')]
    if status == 'running':
        rows = [{**row, 'status': 'pending', 'message': ''} if row.get('status') == 'canceled' else row
                for row in rows]
    if status != 'running' and len(rows) < len(paths):
        recorded = _rows(result)
        fallback = status if status in {'canceled', 'failed', 'interrupted'} else 'pending'
        rows = [recorded[path].popleft() if recorded[path] else
                {'input': path, 'status': fallback, 'message': result.get('msg', ''), 'outputs': []}
                for path in paths]
    records = [{**row, 'workflowStepId': step_id} for row in rows]
    context.emit(inputItems=[*context.input_items[:offset[0]], *paths],
                 itemResults=[*context.item_results[:offset[1]], *records])


def _index_count(result, key):
    value = result.get(key)
    return value if type(value) is int and value >= 0 else 0


def _merge_index_result(previous, current, canceled):
    """Merge totals only after the indexer has finished enumerating its failures."""
    combined = dict(current)
    failures = current.get('failures')
    if not isinstance(failures, list) or 'indexed' not in current:
        # An interruption does not identify the remaining files. Replaying the
        # previous failure list could re-index documents already committed.
        return combined
    for field in ('indexed', 'skipped', 'filtered', 'truncated', 'empty'):
        combined[field] = _index_count(previous, field) + _index_count(current, field)
    retained = _index_count(previous, 'indexed') + _index_count(previous, 'skipped')
    combined['scanned'] = retained + _index_count(current, 'scanned')
    combined['warnings'] = [warning for result in (previous, current) if isinstance(result.get('warnings'), list)
                            for warning in result['warnings'][:20]][:20]
    combined['failed'] = failures
    if not canceled:
        if retained and failures:
            combined.update(code=0, partial=True, errorCode='PARTIAL_FAILURE')
            if 'success' in combined:
                combined['success'] = True
        combined['msg'] = (f"续跑后新增或更新 {combined['indexed']} 个，跳过 {combined['skipped']} 个，"
                           f"失败 {len(failures)} 个")
    return combined


def files_producer(step):
    """Only the complete, ordered list has a known correspondence after a retry."""
    value = step['args'].get('files')
    match = BINDING.fullmatch(value) if isinstance(value, str) else None
    parts = match.group(1).split('.') if match else []
    if len(parts) == 3 and parts[0] == 'steps' and parts[2] == 'outputPaths':
        return parts[1]
    return None


def _checked_versions(result, *, retained=None):
    versions = mapped_versions(result, retained=retained, inspect=True)
    if (result.get('dryRun') or result.get('errorCode') in {'OUTPUT_CHANGED', 'EXPORT_REVIEW_REQUIRED'}
            or (any(asset.get('markdownImageSignature') for asset in result['outputAssets']) and outputs_missing(result))):
        raise ValueError('原结果不可复用')
    return versions


@dataclass
class DependentBatch:
    """Carry completed per-file work when a producer only fills gaps in its list."""
    producer: str
    versions: dict

    @classmethod
    def plan(cls, step, prior, original, producers, known):
        producer = files_producer(step)
        method = step['method']
        if (not producer or producer not in producers or not original or prior.get('resultRedacted')
                or (prior.get('workdirSignature') and prior['workdirSignature'] != directory_signature())
                or (OPERATIONS[method].batchKey != 'files' and method not in {'format_center_convert', 'pdf_caj_to_pdf'})):
            raise ValueError('无法确认逐文件对应关系')
        # A second dependency may affect every old output, even if the
        # original input paths are still in the new file list.
        other = {key: value for key, value in step['args'].items() if key != 'files'}
        if any(expression.split('.')[0] == 'steps' for _, expression in walk_bindings(other)):
            raise ValueError('处理参数也依赖前序步骤')
        options = resolve(other, known)
        if (any(key.startswith('_') for key in options) or options.get('fileList') or options.get('dryRun')
                or options.get('watermarkImage') or options.get('fontPath')):
            raise ValueError('无法确认原处理参数和外部文件')
        if method == 'format_center_convert' and conversion_targets(options.get('targets') or {}, pinned=True)[0]:
            raise ValueError('逐文件目标格式无法自动套用到补齐的文件')

        # Use the producer from the same historical run as the consumer.
        # A newer retry may have completed that producer but not this branch.
        versions = mapped_versions(original)
        result = prior['result']
        inputs = result.get('inputItems')
        if inputs != list(versions):
            raise ValueError('原输入与前序结果不一致')
        rows = result.get('itemResults') or []
        allowed = _PLAN_STATES - {'skipped'}
        if (len({row['input'] for row in rows}) != len(rows)
                or any(row['input'] not in versions or row.get('status') not in allowed for row in rows)):
            raise ValueError('已有输入记录不完整')
        if method == 'format_center_convert':
            pin_conversion_retry({**options, 'files': inputs}, inputs, rows)
        _checked_versions(result)
        parent, pending = producers[producer]
        if parent['method'] not in MAPPED_EXPORTS | PART_METHODS | _PLANS or parent.get('resultRedacted'):
            raise ValueError('前序结果可能被整体替换')
        retained = None
        if pending is not None:
            # Prove the producer will keep each completed file. In particular
            # a refreshed directory search cannot stand in for that proof.
            batch = ResumeBatch.prepare(parent['method'], resolve(pending, known), parent['result'])
            if not batch:
                raise ValueError('前序步骤无法按原清单补齐')
            retained = batch.retained.values()
        plan = cls(producer, versions)
        plan._verify(parent['result'], retained=retained)
        return plan

    def _verify(self, result, *, retained=None):
        current = _checked_versions(result, retained=retained)
        if (not self.versions.items() <= current.items()
                or [path for path in current if path in self.versions] != list(self.versions)):
            raise ValueError('已处理文件的版本或相对顺序发生变化')
        return list(current)

    def expand(self, previous, context):
        inputs = self._verify(context['steps'][self.producer])
        _checked_versions(previous)
        known = {row['input']: row for row in previous['itemResults']}
        # A second cancellation must still leave one unambiguous manifest.
        rows = [known.get(path) or {'input': path, 'status': 'pending', 'outputs': []} for path in inputs]
        return {**previous, 'inputItems': inputs, 'itemResults': rows}


@dataclass
class ResumeBatch:
    method: str
    inputs: list
    retained: dict

    @property
    def finished(self):
        return len(self.retained) == len(self.inputs)

    def retained_count(self, previous):
        if self.method == 'document_index_build':
            return _index_count(previous, 'indexed') + _index_count(previous, 'skipped')
        return len(self.retained)

    def check_outputs(self):
        if any(row.get('status') == 'success' and not _outputs(row) for row in self.retained.values()):
            raise ValueError('旧记录缺少成功项与输出文件的对应关系，请重新运行工作流')

    @classmethod
    def prepare(cls, method, args, previous):
        """Narrow a fresh copy of resolved arguments. Keep the first batch's stable indices."""
        if not isinstance(previous, dict) or not isinstance(args, dict):
            return None
        if method == 'document_index_build':
            args['files'] = _index_retry_files(args, previous)
            return cls(method, [_path(item) for item in args['files']], {})
        if previous.get('dryRun') or args.get('dryRun'):
            return None
        if method in PART_METHODS:
            if method == 'pdf_page_workbench' and not args.get('separatePages'):
                return None
            selection = part_retry(args, previous)
            if not selection:
                return None
            inputs, retained, subset = selection
            args.update(subset)
            return cls(method, inputs, retained)
        if method == 'file_compress':
            reason = _archive_issue(args, previous, inspect_sources=False)
            if reason:
                raise ValueError(reason)
            if not args.get('fingerprint'):
                # Enforce this inside archive enumeration, after any queue delay.
                args['_retryFilesOnly'] = True
            return None
        descriptor = OPERATIONS.get(method)
        key = descriptor.batchKey if descriptor else None
        if method == 'format_center_convert':
            key = 'files' if args.get('files') else 'fileList'
        if method == 'pdf_caj_to_pdf':
            key = 'files'
        if method == 'format_center_convert' and (previous.get('itemResults') or previous.get('inputItems')):
            # Match the same resolved, de-duplicated manifest as the converter.
            originals, paths = pin_conversion_retry(
                args, _input_manifest(previous), previous.get('itemResults') or [])
        elif key and isinstance(args.get(key), list):
            if not previous.get('itemResults'):
                return None
            originals = args[key]
            paths = [_path(item) for item in originals]
            if not all(paths):
                return None
        elif method in _PLANS or _page_export(method, args):
            if _page_export(method, args):
                signature = _page_retry_version(args, previous)
                if signature:
                    # Recheck in the PDF worker after any queue delay.
                    args['sourceSignature'] = signature
            paths = _input_manifest(previous)
            if not isinstance(paths, list) or not all(isinstance(path, str) and path for path in paths):
                raise ValueError('旧记录的逐项输入格式不完整，请核对后重新运行')
        else:
            return None
        if not paths:
            return None
        known = _rows(previous)
        if method == 'format_center_convert':
            # Windows may report different casing once a missing input exists.
            casing = {os.path.normcase(path): path for path in paths}
            known = defaultdict(deque, {casing[os.path.normcase(key_)]: items for key_, items in known.items()})
        retained, pending = {}, []
        for index, path in enumerate(paths):
            prior = known[path].popleft() if known[path] else None
            if prior and prior.get('status') in _DONE:
                retained[index] = prior
            else:
                pending.append(index)
        if method in _PLANS:
            args['_retryInputs'] = [paths[index] for index in pending]
            args['_inputOrder'] = args.get('_inputOrder') or {path: index for index, path in enumerate(paths)}
            moment = previous.get('moment') or previous.get('inputMoment')
            if method in {'image_batch_rename', 'file_batch_rename'} and moment:
                args['_inputMoment'] = moment
            if method == 'image_batch_rename':
                args['files'] = args['_retryInputs']
        elif method in _PAGES:
            numbers = [path.rpartition('#page=') for path in paths]
            if any(not prefix or not marker or not number.isdecimal() or int(number) <= 0
                   for prefix, marker, number in numbers):
                raise ValueError('旧记录缺少有效的 PDF 页码，请重新运行工作流')
            args['_retryPageNumbers'] = [int(numbers[index][2]) for index in pending]
        else:
            args[key] = [originals[index] for index in pending]
            if method == 'pdf_caj_to_pdf' and '_retryInputs' in args:
                args['_retryInputs'] = [paths[index] for index in pending]
        return cls(method, paths, retained)

    def merge(self, previous, current, *, canceled=False):
        """Build both the standard and legacy contracts from one ordered set of rows."""
        if self.method == 'document_index_build':
            return _merge_index_result(previous, current, canceled)
        new = _rows(current)
        rows = []
        interrupted = current.get('errorCode') == 'INTERRUPTED'
        missing_status = 'interrupted' if interrupted else 'canceled' if canceled else 'failed'
        for index, path in enumerate(self.inputs):
            if index in self.retained:
                rows.append(self.retained[index])
            elif new[path]:
                rows.append(new[path].popleft())
            else:
                rows.append({'input': path, 'status': missing_status, 'outputs': [],
                             'message': current.get('msg') or '未收到此项的完成记录'})
        combined = dict(current)
        combined.update(inputItems=self.inputs, itemResults=rows)
        successes = [row for row in rows if row.get('status') == 'success']
        skipped = [row['input'] for row in rows if row.get('status') == 'skipped']
        failures = [row for row in rows if row.get('status') not in _DONE and row.get('status') != 'canceled']
        assets = {}
        for row in successes:
            for item in _outputs(row):
                assets[_path(item)] = item if isinstance(item, dict) else output_asset(item)
        # An output can arrive just before cancellation interrupts the item's
        # completion event. It is real, but we do not know which input it owns.
        unmatched = []
        if self.method in EXPORT_METHODS:
            for result in (previous, current):
                for asset in result.get('outputAssets') or []:
                    path = _path(asset)
                    if path and path not in assets:
                        unmatched.append(path)
                        assets[path] = asset if isinstance(asset, dict) else output_asset(path)
        combined['outputAssets'] = list(assets.values())
        combined.pop('outputDir', None)
        if self.method in _PLANS or self.method == 'format_center_convert':
            directory = current.get('outputDir') or previous.get('outputDir')
            if directory:
                combined['outputDir'] = directory
        combined = enrich_result(self.method, combined)
        if self.method in _FILES:
            combined['files'] = list(combined['outputPaths'])
        if self.method in _PLANS:
            if previous.get('moment') or previous.get('inputMoment'):
                combined.setdefault('moment', previous.get('moment') or previous['inputMoment'])
            _plan_fields(self.method, previous, combined, rows, skipped, failures)
        else:
            _file_fields(self.method, previous, combined, rows, successes, failures)
        errors = {item['input']: item for item in current.get('failures') or [] if item.get('input')}
        combined['failures'] = [errors.get(row['input']) or {'input': row['input'], 'error': row.get('message', '')}
                                for row in failures]
        if not canceled:
            # Keep a lost worker's uncertainty across both automatic retries
            # and later workflow resumes. Do not turn a failed finalization
            # (e.g. saving the undo journal) into success based on file counts.
            if not self.finished and (interrupted or (not failures and current.get('code') != 0
                                                       and current.get('success') is not True)):
                combined.update(code=-1, success=False, partial=False)
                return combined
            partial = bool(successes and failures)
            ok = bool(successes or not failures)
            combined.update(code=0 if ok else -1, partial=partial)
            if 'success' in combined:
                combined['success'] = ok
            if not failures:
                combined.pop('errorCode', None)
            elif partial:
                combined['errorCode'] = 'PARTIAL_FAILURE'
            counts = f'续跑后共成功 {len(successes)} 项，跳过 {len(skipped)} 项，失败 {len(failures)} 项'
            if self.method == 'format_center_convert':
                counts += conversion_review_message(combined)
            reason = failures[0].get('message') if failures else ''
            combined['msg'] = counts + (f'：{reason}' if reason else '')
            if unmatched or (self.method in PART_METHODS and current.get('code') != 0
                             and not current.get('inputItems') and not current.get('itemResults')):
                reason = ('有已发布的文件无法对应到输入，请先核对输出目录'
                          if unmatched else current.get('msg') or '未能核对原分组计划，请重新预览')
                combined.update(code=-1, success=False, partial=False, errorCode='EXPORT_REVIEW_REQUIRED', msg=reason)
        return combined


def _conversion_fields(previous, combined, successes, failures):
    """Rebuild metadata in publication order, never add paths from a receipt."""
    details = {path: {'path': path} for path in combined['files']}

    def collect(group, allowed=None):
        if not isinstance(group, list):
            return
        for item in group:
            # Older results sometimes only recorded path strings.
            path = item.get('path') if isinstance(item, dict) else None
            if not isinstance(path, str) or path not in details or (allowed is not None and path not in allowed):
                continue
            details[path].update(item)

    collect(previous.get('outputs'))
    collect(combined.get('outputs'))
    for row in successes:
        # Interrupted conversions can have only the per-input receipts. Limit
        # their details to the artifacts actually published for this input.
        paths = {_path(item) for item in _outputs(row)}
        collect(row.get('outputDetails'), paths)
        for path in paths:
            if path not in details:
                continue
            for key in ('input', 'targetFormat', 'engine'):
                if isinstance(row.get(key), str) and row[key]:
                    details[path].setdefault(key, row[key])

    outputs = list(details.values())
    # Legacy workflows can have batch-only warnings. Include them once, even
    # when a second resumption already restored them to the previous result.
    warnings = conversion_warnings([*outputs, previous, combined])
    combined.update(outputs=outputs, warnings=warnings, succeeded=len(successes), failed=len(failures),
                    **conversion_review(outputs))
    engines = list(dict.fromkeys(item['engine'] for item in outputs
                                 if isinstance(item.get('engine'), str) and item['engine']))
    if engines:
        combined['engines'] = engines
        name = '、'.join(engines)
        # Preserve the author and license when a single engine supplied them.
        metadata = (result.get('engine') for result in (combined, previous))
        combined['engine'] = next((item for item in metadata if isinstance(item, dict) and item.get('name') == name),
                                  {'name': name})


def _file_fields(method, previous, combined, rows, successes, failures):
    if method == 'format_center_convert':
        _conversion_fields(previous, combined, successes, failures)
        return
    if method in _PAGES or method in PART_METHODS:
        return
    details = {item['output']: item for result in (previous, combined) for item in result.get('items') or []
               if item.get('output')}
    items = []
    for row in rows:
        if row.get('status') == 'success':
            for asset in _outputs(row):
                path = _path(asset)
                item = row.get('detail') or details.get(path) or {'source': row['input']}
                items.append({**item, 'output': path})
        elif method == 'pdf_caj_to_pdf':
            items.append({'source': row['input'], 'output': '', 'status': 'error', 'error': row.get('message', '')})
    combined['items'] = items
    if method == 'pdf_caj_to_pdf':
        combined.update(successCount=len(successes), failedCount=len(failures), output=combined.get('outputDir', ''))
    elif method == 'word_batch_replace':
        if all('replaced' in item for item in items):
            combined['totalReplaced'] = sum(item['replaced'] for item in items)
        else:
            # Canceled legacy workers did not report individual replacement counts.
            combined.pop('totalReplaced', None)


def _plan_fields(method, previous, combined, rows, skipped, failures):
    """Keep real mappings and skip decisions. Never promote a preview destination to an output."""
    field = {'file_batch_copy': 'preview', 'file_batch_rename': 'renamed'}.get(method, 'operations')
    details = {record['from']: record for result in (previous, combined)
               for key in (field, 'notApplied', 'previewRows') for record in result.get(key) or []
               if isinstance(record, dict) and isinstance(record.get('from'), str)}
    sizes = {asset['path']: asset.get('size') for asset in combined.get('outputAssets') or []
             if isinstance(asset, dict) and isinstance(asset.get('path'), str)}
    done, other, ordered = [], [], []
    # Rows already follow the original input order. Legacy mappings omit the
    # index and size, while a reviewed subset can have non-contiguous indices.
    for position, row in enumerate(rows):
        source = row['input']
        detail = details.get(source)
        index = detail.get('index') if detail else None
        if type(index) is not int or index < 0:
            index = position
        if row.get('status') == 'success':
            for asset in _outputs(row):
                path = _path(asset)
                matches = detail and detail.get('to') == path
                record = dict(detail) if matches else {'from': source, 'to': path}
                record.update(index=index if matches else position, status='done')
                if type(record.get('size')) is not int or record['size'] < 0:
                    size = sizes.get(path)
                    record['size'] = size if type(size) is int and size >= 0 else None
                done.append(record)
                ordered.append(record)
        elif detail:
            record = {**detail, 'index': index, 'status': row.get('status') or 'pending'}
            if row.get('message'):
                record['reason'] = row['message']
            other.append(record)
            ordered.append(record)
    combined[field] = ordered if method == 'file_batch_copy' else done
    combined['skipped'] = len(skipped) if method == 'file_batch_copy' else skipped
    if method == 'image_batch_rename':
        combined['previewRows'] = ordered
        return
    total = sum(record.get('size') or 0 for record in done)
    summary = {**(previous.get('summary') or {}), **(combined.get('summary') or {})}
    summary.update(matched=len(combined['inputItems']), processed=len(done), skipped=len(skipped),
                   failed=len(failures), totalBytes=total, totalSize=format_bytes(total))
    combined['summary'] = summary
    if method == 'file_batch_copy':
        combined.update(copied=len(done), size=total, sizeText=summary['totalSize'])
    else:
        combined['notApplied'] = other
    if method == 'file_auto_classify':
        categories = Counter(record.get('category') or str(Path(record['to']).parent.name) for record in done)
        combined['categories'] = [{'label': name, 'count': count} for name, count in categories.most_common()]
