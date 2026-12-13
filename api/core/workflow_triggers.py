"""Shared validation for editing and running local trigger definitions."""
from __future__ import annotations

import copy
import math
import re
from pathlib import Path


def _trigger(kind, options, current, now, trigger_id, input_data):
    previous = current or {}
    revision = options.get('expectedUpdatedAt')
    if revision is not None and previous.get('updatedAt') != revision:
        raise ValueError('触发器已被修改或删除，请刷新并重新编辑')
    default = '周期任务' if kind == 'schedule' else '目录监听'
    return {
        'id': trigger_id,
        'workflowId': str(options.get('workflowId') or ''),
        'name': (str(options.get('name') or '').strip() or default)[:120],
        'enabled': bool(options.get('enabled', previous.get('enabled', True))),
        'input': input_data,
        'updatedAt': now,
        **{key: previous[key] for key in ('lastError', 'lastTaskId', 'lastRunAt', 'lastEventAt', 'lastPath') if key in previous},
    }


def schedule_definition(options, current, now, trigger_id, input_data):
    schedule = _trigger('schedule', options, current, now, trigger_id, input_data)
    minutes = max(1, min(int(options.get('intervalMinutes') or 60), 525_600))
    keep_next = current and current.get('intervalMinutes') == minutes and current.get('enabled') == schedule['enabled']
    next_run = options.get('nextRunAt')
    if not next_run and keep_next:
        # Editing an old record must be able to repair a malformed timestamp.
        # The editor only asks for an interval, not the previous timestamp.
        try:
            previous = float(current.get('nextRunAt') or 0)
        except (ValueError, TypeError, OverflowError):
            previous = 0
        if previous > 0 and math.isfinite(previous):
            next_run = previous
    next_run = float(next_run or now + minutes * 60)
    if not math.isfinite(next_run):
        raise ValueError('下次运行时间无效')
    schedule.update(intervalMinutes=minutes, nextRunAt=next_run)
    schedule.setdefault('lastRunAt', options.get('lastRunAt'))
    return schedule


def watch_definition(options, current, now, trigger_id, input_data):
    watch = _trigger('watch', options, current, now, trigger_id, input_data)
    raw_path = str(options.get('path') or '').strip()
    if not raw_path:
        raise ValueError('请选择监听目录')
    directory = Path(raw_path).expanduser().resolve()
    if not directory.is_dir():
        raise ValueError('监听目录不存在')
    extensions = options.get('extensions') or []
    if isinstance(extensions, str):
        extensions = re.split(r'[,，;；\s]+', extensions)
    if not isinstance(extensions, list):
        raise ValueError('请填写扩展名列表')
    normalized = {str(item).strip().lower().removeprefix('*.').lstrip('.') for item in extensions}
    normalized.discard('')
    if any('/' in ext or '\\' in ext or '*' in ext for ext in normalized):
        raise ValueError('请填写文件扩展名，如 pdf,png,jpg')
    watch.update(path=str(directory), extensions=sorted(normalized), recursive=bool(options.get('recursive', False)),
                 debounceSeconds=max(1, min(int(options.get('debounceSeconds') or 3), 3600)))
    watch.setdefault('lastEventAt', options.get('lastEventAt'))
    if not str(options.get('name') or '').strip():
        watch['name'] = directory.name or '目录监听'
    return watch


def matches_file(watch, path):
    extensions = watch.get('extensions') or []
    if not extensions:
        return True
    name = path.name.lower()
    return any(name.endswith('.' + extension) for extension in extensions)


def _trigger_values(kind, definition, directory=None, path=None):
    """Shared defaulting rules. Only the real dispatch validates disk paths."""
    inputs = copy.deepcopy(definition.get('input') or {})
    if not isinstance(inputs, dict):
        raise ValueError('触发器运行输入必须是对象')
    if kind != 'watch':
        return inputs, {}
    watch_data = {'directory': str(directory), 'watchId': definition['id']}
    if path is not None:
        if not inputs.get('filePath'):
            inputs['filePath'] = str(path)
        if not inputs.get('files'):
            inputs['files'] = [str(path)]
        watch_data['path'] = str(path)
    return inputs, watch_data


def trigger_preflight_inputs(kind, definition):
    """Simulate one automatic file event without scanning, opening or creating anything."""
    if kind != 'watch':
        return _trigger_values(kind, definition)
    directory = Path(definition['path'])
    extension = next(iter(definition.get('extensions') or []), 'pdf')
    return _trigger_values(kind, definition, directory, directory / f'示例文件.{extension}')


def trigger_inputs(kind, definition, selected_file=None):
    if kind != 'watch':
        return _trigger_values(kind, definition)
    directory = Path(definition['path']).resolve()
    path = None
    if selected_file:
        path = Path(selected_file).expanduser().resolve()
        if not path.is_file() or directory not in path.parents or (not definition.get('recursive') and path.parent != directory):
            raise ValueError('请选择监听范围内的文件')
        if not matches_file(definition, path):
            raise ValueError('所选文件与监听扩展名不符')
    return _trigger_values(kind, definition, directory, path)
