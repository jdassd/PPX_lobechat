"""Resume file exports only when their publication boundary is identifiable."""
from __future__ import annotations

import hashlib
import json
import os
from collections import Counter
from pathlib import Path

from api.core.context import TaskCancelled, checkpoint, current_context, iter_progress, record_inputs
from api.core.outputs import output_asset
from api.core.task_lineage import recorded_files

PART_METHODS = frozenset({'pdf_split', 'pdf_multi_cut', 'pdf_page_workbench', 'word_split'})
SINGLE_EXPORTS = frozenset({
    'image_crop', 'image_concat', 'image_to_pdf', 'format_center_images_to_pdf', 'format_center_merge_pdfs',
    'pdf_compress', 'pdf_merge', 'pdf_cut', 'pdf_extract_text', 'pdf_to_word', 'pdf_secure',
    'word_cut', 'word_merge', 'excel_merge_tables', 'excel_quality_report', 'excel_compare',
    'video_format_convert', 'video_compress', 'video_cut', 'video_extract_audio', 'video_concat',
    'file_deduplicate_report', 'ocr_image', 'seal_generate', 'webauto_export',
})
MAPPED_EXPORTS = frozenset({
    'image_format_convert', 'image_batch_compress', 'image_add_watermark', 'image_rotate_flip',
    'word_batch_replace', 'format_center_convert', 'pdf_caj_to_pdf', 'pdf_convert_to_images', 'pdf_convert_to_scan',
})
_GUIDANCE = {
    'pdf_split': '请核对输出目录和拆分预览，在「按页码切割」中只填写剩余页码组',
    'pdf_multi_cut': '请对照输出清单，在「按页码切割」中只填写剩余页码组',
    'pdf_page_workbench': '请对照输出清单，在页面工作台只选择尚未导出的页面',
    'word_split': '请核对拆分预览与输出目录，按剩余页码切割，或将剩余章节另存为文档后拆分',
    'pdf_extract_images': '请核对已提取的图片，在「提取图片」中选择剩余页码，同一页的图片需单独核对',
    'excel_split_by_column': '请核对拆分预览，将未完成的分组另存为工作簿后再拆分',
    'excel_process': '请核对分组表、汇总表和 JSON，只选择缺少的导出项或另存未完成的分组再处理',
    'ocr_pdf': '请核对输出目录，只选择尚未生成的文本或可搜索 PDF',
    'ocr_table': '请核对输出目录，只选择尚未导出的格式和页码',
}
EXPORT_METHODS = frozenset(_GUIDANCE) | MAPPED_EXPORTS | SINGLE_EXPORTS
_MISMATCH = '上次的分组清单、输出文件与完成记录无法一一对应'


def merge_publications(result, published):
    """An error result can have an empty outputAssets list even after files were published."""
    if not published or result.get('dryRun'):
        result.setdefault('outputAssets', [])
        return
    assets = recorded_files(published, result.get('outputAssets') or [], include_internal=True)
    result['outputAssets'] = assets
    files = {item['path']: None for item in assets if item.get('kind') != 'directory'}
    # Keep the public operation's path order (e.g. Excel summaries) for bindings.
    ordered = {path: None for path in result.get('outputPaths') or [] if isinstance(path, str) and path in files}
    if result.get('partial') or (result.get('code') != 0 and result.get('success') is not True):
        # Keep files without a completion receipt visible in history, but
        # don't add them to the successful outputs consumed by later steps.
        for row in result.get('itemResults') or []:
            if not isinstance(row, dict) or row.get('status') != 'success':
                continue
            for item in row.get('outputs') or row.get('outputAssets') or []:
                name = item.get('path') if isinstance(item, dict) else item
                if isinstance(name, str) and name in files:
                    ordered[name] = None
        result['outputPaths'] = list(ordered)
    else:
        result['outputPaths'] = list(ordered | files)


def _version(source):
    info = source.stat()
    return f'{info.st_size}:{info.st_mtime_ns}'


def _paths(previous):
    paths = set()
    for key in ('outputAssets', 'outputPaths', 'outputs', 'files', 'groupFiles', 'combinedPath', 'jsonPath',
                'textOutput', 'pdfOutput'):
        values = previous.get(key) or []
        for item in values if isinstance(values, list) else [values]:
            if isinstance(item, dict) and item.get('kind') == 'directory':
                continue
            name = item.get('path') if isinstance(item, dict) else item
            if isinstance(name, str) and name:
                paths.add(os.path.normcase(name))
    return paths


def uncertain_publication(previous, status, *, per_item=False):
    """A process can vanish after publishing files and before its next durable progress report."""
    if (previous.get('errorCode') != 'INTERRUPTED'
            and not (status == 'interrupted' and 'code' not in previous
                     and previous.get('startedAt', True) is not None)):
        return False
    if not per_item:
        return True
    # The last manifest may already have a terminal receipt for every occurrence,
    # including explicit failures. A synthesized pending/canceled row is not proof.
    inputs, rows = previous.get('inputItems'), previous.get('itemResults')
    if (not isinstance(inputs, list) or not inputs or not isinstance(rows, list) or len(inputs) != len(rows)
            or not all(isinstance(path, str) and path for path in inputs)):
        return True
    for row in rows:
        if (not isinstance(row, dict) or not isinstance(row.get('input'), str)
                or row.get('status') not in ('success', 'failed', 'skipped')):
            return True
        outputs = row.get('outputs') or row.get('outputAssets') or []
        if not isinstance(outputs, list) or bool(outputs) != (row['status'] == 'success'):
            return True
    return Counter(inputs) != Counter(row['input'] for row in rows)


def single_export_issue(previous, status):
    # A successful consumer of a newly regenerated producer is intentionally
    # rebuilt from that new input. It is not a retry of the same export.
    if previous.get('_dependencyRerun') and status == 'success' and not previous.get('partial'):
        return ''
    if (_paths(previous) or any(isinstance(previous.get(key), str) and previous[key]
                                for key in ('output', 'outputPath', 'file'))):
        return '已有成品写入记录，请先核对结果文件。如需重新生成，请从原工具发起新任务'
    if uncertain_publication(previous, status):
        return '处理异常中断，无法确认成品是否已写入。请先核对输出目录，再决定是否重新生成'
    return ''


def _multiple(method, args):
    if method == 'pdf_page_workbench':
        return bool(args.get('separatePages'))
    if method == 'excel_split_by_column':
        return args.get('splitTarget') != 'sheets'
    if method == 'excel_process':
        return bool(args.get('groupBy') and (args.get('exportGroups', True)
                                             or (args.get('exportJson', True) and args.get('exportCombined'))))
    if method == 'ocr_pdf':
        return str(args.get('outputMode') or 'both').strip().lower() == 'both'
    if method == 'ocr_table':
        return str(args.get('outputFormat') or 'xlsx').strip().lower() in {'csv', 'all'}
    return True


def _check_asset(asset, *, inspect):
    if not isinstance(asset, dict):
        raise ValueError(_MISMATCH)
    name = asset.get('path')
    if (not isinstance(name, str) or not os.path.isabs(name) or asset.get('kind') != 'file'
            or not asset.get('exists') or not isinstance(asset.get('modified'), str)
            or type(asset.get('size')) is not int):
        raise ValueError('缺少已导出文件的有效版本')
    if inspect:
        checkpoint()
        current = output_asset(name)
        if (current['kind'] != 'file' or current['size'] != asset['size']
                or current.get('modified') != asset['modified']):
            raise ValueError(f'已导出文件发生变化或已移走（{Path(name).name}）')
    return os.path.normcase(name)


def has_mapped_outputs(method, args, result):
    if method not in MAPPED_EXPORTS or (method == 'pdf_convert_to_scan' and args.get('outputType') == 'pdf'):
        return False
    rows = result.get('itemResults') or []
    return bool(_paths(result) or not isinstance(rows, list) or any(
        not isinstance(row, dict) or row.get('status') == 'success' or row.get('outputs') or row.get('outputAssets')
        for row in rows
    ))


def dependency_review(result, error=None):
    count = len(_paths(result))
    saved = f'已有 {count} 份输出' if count else '已有逐项记录'
    reason = str(error) if isinstance(error, ValueError) else '无法逐项核对原输入和输出'
    return (f'前序结果需要更新，本步骤{saved}，{reason}。为避免重复导出，已停止续跑。'
            '请从运行记录打开关联任务，核对成功项。在原工具补齐前序失败项后，只选择本步骤未处理的文件')


def mapped_versions(result, *, retained=None, inspect=False):
    """Require original publication versions in both the manifest and the item receipts."""
    paths = result.get('outputPaths')
    if not isinstance(paths, list) or not paths or not all(isinstance(path, str) for path in paths):
        raise ValueError(_MISMATCH)
    versions = {}
    for asset in result.get('outputAssets') or []:
        path = _check_asset(asset, inspect=inspect)
        if inspect and os.path.normcase(Path(asset['path']).resolve(strict=True)) != path:
            # The conversion engine canonicalizes paths when building its input
            # list. A redirected parent must not create a second identity.
            raise ValueError('文件的实际路径与原清单不一致')
        if asset['path'] in versions:
            raise ValueError(_MISMATCH)
        versions[asset['path']] = (asset['size'], asset['modified'])
    identities = {os.path.normcase(path) for path in paths}
    if len(identities) != len(paths) or set(paths) != versions.keys() or identities != _paths(result):
        raise ValueError(_MISMATCH)
    seen = set()
    rows = (result.get('itemResults') or []) if retained is None else retained
    for row in rows:
        files = row.get('outputs') or row.get('outputAssets') or []
        if ((row.get('status') == 'success') != bool(files)
                or (row.get('outputs') and row.get('outputAssets') and row['outputs'] != row['outputAssets'])):
            raise ValueError(_MISMATCH)
        for asset in files:
            _check_asset(asset, inspect=False)
            path = asset['path']
            if path in seen or versions.get(path) != (asset['size'], asset['modified']):
                raise ValueError(_MISMATCH)
            seen.add(path)
    if seen != versions.keys():
        raise ValueError(_MISMATCH)
    return {path: versions[path] for path in paths}


def _selection(plan, completed, *, inspect):
    count = plan.get('count')
    if (type(count) is not int or count < 1 or not plan.get('digest') or not plan.get('version')
            or not isinstance(completed, dict)):
        raise ValueError(_MISMATCH)
    seen = set()
    for key, asset in completed.items():
        if not isinstance(key, str) or not key.isdecimal() or not 1 <= int(key) <= count or key != str(int(key)):
            raise ValueError(_MISMATCH)
        path = _check_asset(asset, inspect=inspect)
        if path in seen:
            raise ValueError(_MISMATCH)
        seen.add(path)
    return [number for number in range(1, count + 1) if str(number) not in completed]


def part_retry(args, previous, *, inspect=False):
    """Keep original numbering across both full workflow results and subset-only task retries."""
    rows = previous.get('itemResults') or []
    if not isinstance(rows, list):
        raise ValueError(_MISMATCH)
    successes = [row for row in rows if isinstance(row, dict) and row.get('status') == 'success']
    last = args.get('_retryPartPlan') or {}
    if not isinstance(last, dict):
        raise ValueError(_MISMATCH)
    if not successes and not _paths(previous) and not last:
        return None
    paths = previous.get('inputItems')
    plan = successes[0].get('partPlan') if successes else last.get('plan')
    if not isinstance(plan, dict) or (last and last.get('plan') != plan):
        raise ValueError('旧记录没有可复用的分组清单和版本')
    source = plan.get('source')
    if not isinstance(source, str) or not os.path.isabs(source):
        raise ValueError(_MISMATCH)
    if last and not paths and not rows:
        # A queued subset can itself be canceled before reaching record_inputs.
        paths = [f'{source}#part={number}' for number in args.get('_retryPartNumbers') or []]
    if not isinstance(paths, list) or not paths:
        raise ValueError(_MISMATCH)
    completed = dict(last.get('completed') or {})
    if plan.get('count') != len(paths) + len(completed):
        raise ValueError(_MISMATCH)
    selected = _selection(plan, completed, inspect=False)
    if (selected != args.get('_retryPartNumbers', selected)
            or paths != [f'{source}#part={number}' for number in selected]):
        raise ValueError(_MISMATCH)
    if inspect:
        current = args.get('filePath')
        if (not current or Path(current).expanduser().absolute() != Path(source)
                or _version(Path(source)) != plan['version']):
            raise ValueError('源文件已改变，不能混用两个版本的分组')
    indices = {path: position for position, path in enumerate(paths)}
    retained, confirmed, seen = {}, set(), set()
    for row in rows:
        path = row.get('input') if isinstance(row, dict) else None
        if not isinstance(path, str) or path not in indices or path in seen:
            raise ValueError(_MISMATCH)
        seen.add(path)
        outputs = row.get('outputs') or row.get('outputAssets') or []
        if row.get('status') != 'success':
            if outputs or row.get('status') not in {'pending', 'failed', 'canceled', 'interrupted'}:
                raise ValueError(_MISMATCH)
            continue
        if row.get('partPlan') != plan or not isinstance(outputs, list) or len(outputs) != 1:
            raise ValueError(_MISMATCH)
        index = indices[path]
        retained[index] = row
        completed[str(selected[index])] = outputs[0]
        confirmed.add(_check_asset(outputs[0], inspect=False))
    if _paths(previous) != confirmed:
        raise ValueError(_MISMATCH)
    receipts = {asset['path']: asset for asset in completed.values()}
    for item in previous.get('outputAssets') or []:
        if isinstance(item, dict) and item.get('modified') is not None:
            receipt = receipts.get(item.get('path'))
            if not receipt or any(receipt.get(key) != item.get(key) for key in ('size', 'modified')):
                raise ValueError('输出清单中的文件版本与逐项记录不一致')
    pending = _selection(plan, completed, inspect=inspect)
    return paths, retained, {'_retryPartNumbers': pending, '_retryPartPlan': {'plan': plan, 'completed': completed}}


def export_issue(method, args, previous, status, *, inspect=False, mapped_rows=()):
    if (method not in EXPORT_METHODS or args.get('dryRun') is True or previous.get('dryRun') is True
            or (method in {'ocr_image', 'ocr_pdf', 'ocr_table', 'pdf_extract_text'} and args.get('saveFile') is False)):
        return ''
    if (method in SINGLE_EXPORTS or not _multiple(method, args)
            or (method == 'pdf_convert_to_scan' and args.get('outputType') == 'pdf')):
        return single_export_issue(previous, status)
    interrupted = uncertain_publication(previous, status, per_item=method in MAPPED_EXPORTS | PART_METHODS)
    published = _paths(previous)
    count = len(published)
    if method in MAPPED_EXPORTS:
        if previous.get('errorCode') == 'EXPORT_REVIEW_REQUIRED':
            return '上次未能核对导出清单，请在运行记录核对成功项，在原工具只选择未处理的文件'
        if previous.get('_dependencyRerun') and has_mapped_outputs(method, args, previous):
            return dependency_review(previous)
        if interrupted:
            return ('处理异常中断，最后写入的文件与逐项记录可能不一致。'
                    '请核对输出目录，在原工具中只选择尚未处理的文件或页面')
        if not count:
            return ''
        if (not previous.get('itemResults') and previous.get('failures') and status == 'partial'
                and 'startedAt' in previous and method not in {'pdf_convert_to_images', 'pdf_convert_to_scan'}):
            # Legacy ordinary tasks with a complete failure list are narrowed
            # separately by task_retry._limit_legacy_retry before dispatch.
            return ''
        confirmed = set()
        for item in mapped_rows:
            if item.get('status') == 'success':
                confirmed.update(_paths({'outputs': item.get('outputs') or item.get('outputAssets')}))
        if published - confirmed:
            return (f'已记录 {count} 份输出，其中 {len(published - confirmed)} 份缺少对应的成功记录。'
                    '请检查结果目录，在工具中只选择尚未处理的文件或页面')
        return ''
    prior = args.get('_retryPartPlan') or {}
    if isinstance(prior, dict) and isinstance(prior.get('completed'), dict):
        count += len(prior['completed'])
    if not count and not interrupted and status != 'partial' and not previous.get('partial'):
        return ''
    if interrupted:
        reason = '上次异常中断，无法确认最后写入的文件'
    elif previous.get('errorCode') == 'EXPORT_REVIEW_REQUIRED':
        reason = '上次导出未能核对分组计划或完整文件清单'
    elif previous.get('_dependencyRerun'):
        reason = '前序步骤需要重新执行，不能与已导出的内容合并'
    elif method not in PART_METHODS:
        reason = '无法准确对应尚未生成的文件'
    else:
        try:
            subset = part_retry(args, previous, inspect=inspect)
            if subset:
                # Ordinary tasks create a separate retry record. Workflows can
                # instead reuse a complete batch and continue to the next step.
                if 'startedAt' in previous and not subset[2]['_retryPartNumbers']:
                    return f'已记录 {count} 份输出，所有分组均已完成，请直接核对结果文件'
                return ''
            reason = _MISMATCH
        except (ValueError, OSError, TypeError, OverflowError) as exc:
            reason = str(exc) if isinstance(exc, ValueError) else _MISMATCH
    return f'已记录 {count} 份输出，{reason}。{_GUIDANCE[method]}'


def export_parts(method, source, version, options, directory, groups, write_part, *, stem=''):
    """Plan the complete document before writing. Persist only a digest and physical part numbers."""
    source = source.absolute()
    digest = hashlib.sha256()
    digest.update(json.dumps([method, str(source), str(directory.absolute()), version]).encode())
    labels = []
    for name, indices, label in groups:
        checkpoint()
        digest.update(json.dumps([name, list(indices)], separators=(',', ':')).encode())
        labels.append(label)
    plan = {'digest': digest.hexdigest(), 'count': len(labels), 'version': version,
            'source': str(source), 'stem': stem}
    retry = options.get('_retryPartPlan') or {}
    # All filesystem checks belong here, outside the task store's queue lock.
    completed = retry.get('completed', {}) if isinstance(retry, dict) else {}
    try:
        if not isinstance(retry, dict) or (retry and retry.get('plan') != plan):
            raise ValueError('分组计划或源文件已改变')
        numbers = _selection(plan, completed, inspect=True)
        if not numbers or numbers != options.get('_retryPartNumbers', numbers):
            raise ValueError('没有可核对的剩余分组')
        if _version(source) != version:
            raise ValueError('源文件已改变')
    except (OSError, ValueError) as exc:
        count = len(completed) if isinstance(completed, dict) else 0
        return {'code': -1, 'errorCode': 'EXPORT_REVIEW_REQUIRED', 'files': [], 'outputAssets': [],
                'msg': f'已记录 {count} 份输出，{exc}。{_GUIDANCE[method]}'}
    paths = [f'{source}#part={number}' for number in numbers]
    record_inputs(paths)
    files, rows, assets, failures = [], [], [], []
    context = current_context()
    for position, number in enumerate(iter_progress(numbers, '正在导出文档分组')):
        row = {'input': paths[position], 'outputs': [], 'partPlan': plan}
        try:
            if _version(source) != version:
                raise ValueError('源文件已改变，已停止写入其余分组')
            final = write_part(number - 1)
            asset = output_asset(final)
            _check_asset(asset, inspect=False)
            files.append(str(final))
            assets.append(asset)
            row.update(status='success', outputs=[asset], message=labels[number - 1])
        except TaskCancelled:
            raise
        except Exception as exc:
            checkpoint()
            message = f'第 {number} 份导出失败：{exc}'
            failures.append({'input': row['input'], 'error': message})
            row.update(status='failed', message=message)
        rows.append(row)
        if context:
            context.emit(itemResult=row)
        if failures:
            break
    message = f'已导出 {len(files)} 份文档'
    if failures:
        message += f'，剩余 {len(numbers) - len(files)} 份未完成。{failures[0]["error"]}'
    return {
        'code': 0 if files else -1, 'msg': message, 'files': files, 'outputPaths': files,
        'outputAssets': assets, 'outputDir': str(directory), 'partial': bool(files and failures),
        'failures': failures, 'inputItems': paths, 'itemResults': rows,
    }
