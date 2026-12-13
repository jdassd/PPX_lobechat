"""Compile one naming rule for both preview and execution."""
from __future__ import annotations

import re
from datetime import datetime

from api.core.outputs import name_length

_WINDOWS_DEVICE = re.compile(r'^(?:con|prn|aux|nul|com[1-9¹²³]|lpt[1-9¹²³])$', re.I)
_VARIABLE = re.compile(r'\{(index(?::(\d+))?|name|ext|folder|date|time|datetime|year|month|day|hour|minute|second)\}')
_DATE_FORMATS = {
    'date': '%Y%m%d', 'time': '%H%M%S', 'datetime': '%Y%m%d_%H%M%S',
    'year': '%Y', 'month': '%m', 'day': '%d', 'hour': '%H', 'minute': '%M', 'second': '%S',
}


def validate_leaf(name):
    if not name or name in {'.', '..'} or name.endswith((' ', '.')):
        raise ValueError('名称不能为空，也不能以空格或句点结尾')
    if re.search(r'[<>:"/\\|?*\x00-\x1f]', name) or _WINDOWS_DEVICE.fullmatch(name.split('.')[0].rstrip()):
        raise ValueError(f'名称包含不支持的字符或保留名称：{name[:80]}')
    if name_length(name) > 255:
        raise ValueError('文件名过长，请缩短命名规则')
    return name


def _pad(index, width):
    width = int(width)
    if not 1 <= width <= 255:
        raise ValueError('序号位数应在 1 到 255 之间')
    return str(index).zfill(width)


def _replacement(rule, params):
    case_sensitive = params.get('caseSensitive', True)
    count = 0 if params.get('replaceAll', True) else 1
    value = params.get('replace') or ''
    if rule == 'case':
        choices = {'lower': str.lower, 'upper': str.upper, 'title': str.title, 'sentence': str.capitalize}
        transform = choices.get(params.get('textCase', 'lower'))
        if not transform:
            raise ValueError('请选择大小写格式')
        return transform
    pattern = params.get('pattern' if rule == 'regex' else 'search')
    if not pattern:
        raise ValueError('请填写正则表达式' if rule == 'regex' else '请填写查找文本')
    try:
        matcher = re.compile(pattern if rule == 'regex' else re.escape(pattern), 0 if case_sensitive else re.I)
        # Validate the replacement even if none of the names match. A literal
        # replacement is never interpreted as a regex capture or escape.
        if rule == 'regex':
            matcher.sub(value, '', count=count)
    except (re.error, IndexError) as exc:
        raise ValueError(f'正则表达式或分组引用无效：{exc}') from exc
    replacement = value if rule == 'regex' else lambda _match: value
    return lambda text: matcher.sub(replacement, text, count=count)


def rename_rule(options, moment):
    rule = str(options.get('rule') or 'sequence').lower()
    params = options.get('ruleParams') or {}
    if not isinstance(params, dict):
        raise ValueError('命名规则参数必须是对象')
    if rule not in {'sequence', 'timestamp', 'template', 'replace', 'regex', 'case'}:
        raise ValueError('不支持该命名规则，请重新选择')
    scope = params.get('scope') or 'stem'
    if scope not in {'stem', 'name', 'extension'}:
        raise ValueError('请选择处理文件名、扩展名或完整名称')
    start = int(params.get('start', 1))
    increment = int(params.get('increment', 1))
    if increment < 1:
        raise ValueError('序号增量必须大于零')
    transform = _replacement(rule, params) if rule in {'replace', 'regex', 'case'} else None
    template = params.get('template') or '{name}_{index}'
    if len(template) > 1024:
        raise ValueError('命名模板过长，请缩短后重试')
    prefix = params.get('prefix') or 'file_'
    extension = params.get('extension') or ''

    def name_for(path, metadata, position):
        suffix = path.suffix if not extension else '.' + extension.lstrip('.')
        stem = path.stem
        if transform:
            if scope == 'extension':
                if not suffix:
                    return path.name
                new_ext = transform(suffix[1:]).lstrip('.')
                return stem + ('.' + new_ext if new_ext else '')
            if scope == 'name':
                return transform(stem + suffix)
            new_stem = transform(stem)
            if not new_stem:
                raise ValueError('替换后文件名为空')
            return new_stem + suffix

        index = start + position * increment
        padding = params.get('padding') or len(str(index))
        if rule == 'sequence':
            return prefix + _pad(index, padding) + suffix
        date = datetime.fromtimestamp(metadata.st_mtime) if params.get('dateSource') == 'modified' else moment
        if rule == 'timestamp':
            stamp = date.strftime(params.get('format') or '%Y%m%d_%H%M%S')
            return f'{stamp}_{_pad(index, padding)}{suffix}'

        def variable(match):
            key = match.group(1)
            if key.startswith('index'):
                return _pad(index, match.group(2) or padding)
            if key == 'name':
                return stem
            if key == 'ext':
                return suffix
            if key == 'folder':
                return path.parent.name
            return date.strftime(_DATE_FORMATS[key])

        # Expand a template once. Braces occurring in an original name are data.
        result = _VARIABLE.sub(variable, template)
        return result if '{ext}' in template else result + suffix

    def destination(path, metadata, position):
        return path.with_name(validate_leaf(name_for(path, metadata, position))), ''

    return destination
