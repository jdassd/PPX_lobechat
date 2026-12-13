"""Order-preserving image rename plans, subset execution and guarded undo."""
from __future__ import annotations

import re
import time
import uuid
from datetime import datetime
from pathlib import Path
from string import Formatter

from api.core.context import TaskCancelled, checkpoint, iter_progress, publish_output, record_inputs, record_item
from api.core.file_batch import (
    BatchVersions,
    PlanRow,
    TargetNames,
    check_child,
    checked_copy,
    checked_source,
    file_version,
    plan_moment,
    published_version,
    reviewed_positions,
)
from api.core.file_history import MappingJournal, edit_history
from api.core.file_rename import validate_leaf
from api.core.image_render import number
from api.core.outputs import numbered_sibling, output_asset
from api.utils import api_success

_STALE = '图片、顺序或目标名称已变化，请重新预览后执行'
_VARIABLES = {'index', 'number', 'name', 'original', 'folder', 'timestamp', 'datetime', 'date'}


def _template(pattern):
    try:
        tokens = list(Formatter().parse(pattern))
    except ValueError as exc:
        raise ValueError('命名模板中的大括号不匹配') from exc
    for _, variable, spec, conversion in tokens:
        if variable is None:
            continue
        if conversion or variable not in _VARIABLES:
            raise ValueError(f'不支持的模板变量：{variable}')
        if spec and (variable not in {'index', 'number'} or not re.fullmatch(r'0?[1-9]\d?d?', spec)):
            raise ValueError('序号补零可写为 {index:03}，其他变量不支持格式指定')
    return tokens


def _name_rule(opts, moment, total):
    mode = str(opts.get('mode') or 'sequence').lower()
    if mode not in {'sequence', 'timestamp', 'custom'}:
        raise ValueError('请选择序号、时间戳或自定义命名')
    digits = number(opts, 'digits', max(1, len(str(total + 1))), 1, 64)
    first = number(opts, 'startIndex', 1, 0, 10**12)
    increment = number(opts, 'increment', 1, 1, 10**9)
    prefix = 'img_' if opts.get('prefix') is None else str(opts['prefix'])
    suffix = str(opts.get('suffix') or '')
    date_format = str(opts.get('timestampFormat') or '%Y%m%d_%H%M%S')
    modified = opts.get('dateSource') == 'modified'
    tokens = _template(str(opts.get('pattern') or '{name}_{index}')) if mode == 'custom' else []
    override = str(opts.get('extension') or '').lstrip('.') if not opts.get('keepExtension', True) else ''

    def evaluate(path, index, metadata):
        sequence = first + index * increment
        padded = str(sequence).zfill(digits)
        date = datetime.fromtimestamp(metadata.st_mtime) if modified else moment
        if mode == 'timestamp':
            base = f'{prefix}{date.strftime(date_format)}_{padded}{suffix}'
        elif mode == 'custom':
            values = {'index': padded, 'number': padded, 'name': path.stem, 'original': path.stem,
                      'folder': path.parent.name, 'timestamp': str(int(date.timestamp())),
                      'datetime': date.strftime(date_format), 'date': date.strftime('%Y%m%d')}
            pieces = []
            for literal, variable, spec, _ in tokens:
                pieces.append(literal)
                if variable:
                    pieces.append(str(sequence).zfill(int(spec.rstrip('d'))) if spec else values[variable])
            base = ''.join(pieces)
        else:
            base = f'{prefix}{padded}{suffix}'
        if not base:
            raise ValueError('生成的图片名称不能为空')
        extension = '.' + override if override else (path.suffix or '.png')
        return validate_leaf(base + extension)

    return evaluate


def _paths(options):
    raw = options.get('_retryInputs') if '_retryInputs' in options else options.get('files')
    raw = [raw] if isinstance(raw, (str, Path, dict)) else raw
    if not isinstance(raw, (tuple, list)) or not raw:
        raise ValueError('请至少选择一张图片')
    result = []
    for value in raw:
        value = value.get('path') if isinstance(value, dict) else value
        if not value:
            raise ValueError('图片缺少路径')
        result.append(Path(value).expanduser())
    return result


def _reviewed_name(target, name, policy):
    """A deselected earlier collision must not renumber the remaining outputs."""
    if not name or target.name == name:
        return target
    marker = re.search(r'(_(?:[2-9]|[1-9][0-9]+))' + re.escape(target.suffix) + r'\Z', str(name))
    if policy != 'rename' or not marker or numbered_sibling(target, marker.group(1)).name != name:
        raise ValueError(_STALE)
    return target.with_name(validate_leaf(name))


def _plan(opts):
    files = _paths(opts)
    preview = bool(opts.get('dryRun', True))
    review = None if preview else opts.get('review')
    approved = reviewed_positions(review) if review is not None else {}
    positions = sorted(approved)
    original = {Path(path).expanduser(): index for path, index in (opts.get('_inputOrder') or {}).items()}
    if approved and not original and len(files) != len(approved):
        raise ValueError(_STALE)
    moment = plan_moment(opts, review)
    copy = bool(opts.get('copyMode'))
    target_dir = Path(opts['outputDir']).expanduser() if opts.get('outputDir') else None
    if copy and not target_dir:
        first = min(original, key=original.get) if original else files[0]
        target_dir = first.parent / 'image_rename'
    if target_dir is not None and target_dir.exists() and not target_dir.is_dir():
        raise ValueError('输出路径不是目录')
    policy = 'rename' if opts.get('conflictPolicy') == 'rename' else 'skip'
    action = 'copy' if copy else 'rename'
    total = int(review.get('count') or len(positions)) if approved else len(original) or len(files)
    make_name = _name_rule(opts, moment, total)
    seen, targets, rows = set(), {}, []
    for offset, source in enumerate(files):
        checkpoint()
        order = int(original.get(source, -1)) if original else offset
        if order < 0 or (approved and order >= len(positions)):
            raise ValueError(_STALE)
        position = positions[order] if approved else order
        row = PlanRow(position, source, action)
        try:
            metadata = checked_source(source.parent, source)
            row.version = file_version(metadata)
            root = target_dir or source.parent
            target = root / make_name(source, position, metadata)
            if source.absolute() in seen:
                row.status, row.reason = 'skipped', '队列中重复的来源文件'
            else:
                seen.add(source.absolute())
                if approved:
                    name = (review.get('names') or {}).get(str(position))
                    row.target = _reviewed_name(target, name, policy)
                    if row.target != target:
                        row.reason = '同名，保留两份'
                else:
                    row.target = target
                allocator = targets.setdefault(root, TargetNames(root))
                allocator.reserve(row, 'skip' if approved else policy)
        except (OSError, ValueError, OverflowError) as exc:
            row.status, row.reason = 'failed', str(exc)
        if approved and (row.status != 'pending' or row.fingerprint() != approved[position]):
            raise ValueError(_STALE)
        rows.append(row)
    return rows, target_dir, preview, moment


def _verify(row, versions, *, published=False):
    # Once a cross-volume copy is committed, finish the verified source
    # removal and journal entry before honoring cancellation on the next row.
    if not published:
        checkpoint()
    metadata = checked_source(row.source.parent, row.source)
    if not versions.matches(row.version, metadata):
        raise ValueError(_STALE)
    return metadata


def _publish(row, digest, hash_file, versions):
    def verify():
        return _verify(row, versions)

    if row.action == 'rename' and versions.relocate(row.source, row.target, row.version, verify):
        publish_output(row.target)
        return row.target
    final, _ = checked_copy(row.source, row.target, verify, hash_file, digest)
    if row.action == 'rename':
        versions.unlink(row.source, row.version, _verify(row, versions, published=True))
    return final


def rename_images(opts, app_data, hash_file):
    rows, target_dir, preview, moment = _plan(opts)
    identifier = uuid.uuid4().hex if not preview else ''
    history_path = app_data / 'image-rename' / f'{identifier}.json'
    manifest = {'id': identifier, 'schemaVersion': 2, 'copyMode': bool(opts.get('copyMode')),
                'createdAt': time.time(), 'targetDir': str(target_dir or ''), 'mappings': []}
    if not preview:
        check_child(app_data, history_path)
        record_inputs((row.source for row in rows), moment=moment.isoformat())
    done, failures, skipped = [], [], []
    versions = BatchVersions()
    with MappingJournal(history_path, manifest).writing(enabled=not preview) as journal:
        for row in iter_progress(rows, '正在核对图片名称' if preview else '正在批量命名图片'):
            if row.status == 'pending' and not preview:
                record = row.record()
                try:
                    _verify(row, versions)
                    record['signature'] = hash_file(row.source)
                    journal.before(record)
                    final = _publish(row, record['signature'], hash_file, versions)
                    version = file_version(checked_source(final.parent, final))
                    record.update(status='done', to=str(final), publishedVersion=published_version(version))
                    row.status, row.target = 'done', final
                    record_item(row.source, 'success', row.reason, outputs=[output_asset(final)])
                except TaskCancelled:
                    raise
                except Exception as exc:
                    checkpoint()
                    row.status, row.reason = 'failed', str(exc)
                    record.update(status=row.status, reason=row.reason)
                finally:
                    journal.after(record)
            if row.status == 'failed':
                failures.append({'input': str(row.source), 'error': row.reason})
            elif row.status == 'skipped':
                skipped.append(str(row.source))
            else:
                done.append(row.record(preview))
            if not preview and row.status in {'failed', 'skipped'}:
                record_item(row.source, row.status, row.reason)
    message = '命名预览' if preview else '批量命名完成'
    message += f'，{"可处理" if preview else "成功"} {len(done)} 个，跳过 {len(skipped)} 个，失败 {len(failures)} 个'
    payload = {'operations': done, 'skipped': skipped, 'failures': failures, 'partial': bool(done and failures),
               'dryRun': preview, 'moment': moment.isoformat(), 'transactionId': identifier if done else '',
               'previewRows': [row.record(preview) for row in rows], 'code': 0 if preview or done or not failures else -1}
    if target_dir is not None:
        payload['outputDir'] = str(target_dir)
    return api_success(message, **payload)


def undo_images(opts, app_data, hash_file):
    identifier = str(opts.get('transactionId') or '')
    if not identifier or Path(identifier).name != identifier:
        raise ValueError('事务编号无效')
    history_path = app_data / 'image-rename' / validate_leaf(f'{identifier}.json')
    check_child(app_data, history_path)
    restored, removed, skipped, details = [], [], [], []
    versions = BatchVersions()
    with edit_history(history_path) as manifest:
        copy = bool(manifest.get('copyMode'))
        for index, record in enumerate(iter_progress(list(reversed(manifest['mappings'])), '正在撤销图片命名')):
            if record.get('status') == 'undone':
                continue
            row = PlanRow(index, Path(record['to']), 'rename', Path(record['from']))
            try:
                if not row.source.exists() and row.target.is_file():
                    record['status'] = 'undone'
                    continue
                if record.get('status') in {'pending', 'failed'}:
                    raise ValueError('原操作未完整结束，请手动核对')
                if not record.get('publishedVersion'):
                    action = '手动移除副本' if copy else '手动恢复原名'
                    raise ValueError(f'旧批次无法确认图片身份，已保留。请核对原路径和处理后路径再{action}')
                row.version = file_version(checked_source(row.source.parent, row.source))
                if not row.version[1]:
                    raise ValueError('当前磁盘未提供可靠的图片文件标识，已保留。请核对两处路径后手动处理')
                if published_version(row.version) != record['publishedVersion']:
                    raise ValueError('处理后的图片已被替换或修改，保留现有文件')
                signature = record.get('signature')
                if not signature or hash_file(row.source) != signature:
                    raise ValueError('处理后的图片已变化，保留现有文件')
                if copy:
                    before = file_version(checked_source(row.target.parent, row.target))
                    if row.target.samefile(row.source) or hash_file(row.target) != signature:
                        raise ValueError('原图与副本不再是两份相同内容，已保留副本')
                    metadata = _verify(row, versions)
                    if file_version(checked_source(row.target.parent, row.target)) != before:
                        raise ValueError('原图已变化，已保留副本')
                    versions.unlink(row.source, row.version, metadata)
                    removed.append(str(row.source))
                    row.target, row.reason = None, '已核对原图并移除副本'
                    outputs = []
                else:
                    final = _publish(row, signature, hash_file, versions)
                    restored.append(str(final))
                    outputs = [output_asset(final)]
                row.status = 'done'
                record['status'] = 'undone'
                record_item(row.source, 'success', row.reason, outputs=outputs)
            except TaskCancelled:
                raise
            except (OSError, ValueError) as exc:
                row.status, row.reason = 'skipped', str(exc)
                skipped.append({**record, 'reason': row.reason})
                record_item(row.source, 'skipped', row.reason)
            details.append(row.record())
    message = f'已恢复原名 {len(restored)} 个，移除副本 {len(removed)} 个，保留 {len(skipped)} 个'
    return api_success(message, files=restored, removed=removed, skipped=skipped, previewRows=details)
