"""Strict JSON formatting and read-only key/index/wildcard queries."""
from __future__ import annotations

import json
import math
import re
from io import StringIO

from api.core.context import checkpoint


class _Number(str):
    """Keep the original number spelling while formatting, including large IDs and decimals."""


def _strict_object(entries):
    result = {}
    for key, value in entries:
        if key in result:
            raise ValueError('同一对象中存在重复键 ' + json.dumps(key[:80], ensure_ascii=False) + '，请先区分这些键以免丢失数据')
        result[key] = value
    return result


def _invalid_number(raw):
    raise ValueError(f'{raw} 不是标准 JSON 数值')


def _finite_float(raw):
    number = float(raw)
    if not math.isfinite(number):
        raise ValueError('数值超出可处理范围')
    return number


def load_json(text, *, preserve_numbers=False):
    return json.loads(
        text, object_pairs_hook=_strict_object, parse_constant=_invalid_number,
        parse_int=_Number if preserve_numbers else int,
        parse_float=_Number if preserve_numbers else _finite_float,
    )


def json_error(exc):
    explanations = {
        'Expecting value': '此处应为 JSON 值',
        'Expecting property name enclosed in double quotes': '键名须用双引号包围，请检查末尾逗号',
        "Expecting ',' delimiter": '缺少逗号或结束括号',
        "Expecting ':' delimiter": '键名后缺少冒号',
        'Extra data': '顶层值后还有多余内容',
        'Unterminated string starting at': '字符串缺少结束引号',
        'Invalid control character at': '字符串中存在未转义的控制字符',
    }
    reason = explanations.get(exc.msg, exc.msg)
    # Textarea selections are measured in UTF-16 code units, not Unicode code points.
    offset = len(exc.doc[:exc.pos].encode('utf-16-le', errors='surrogatepass')) // 2
    return {
        'message': f'JSON 第 {exc.lineno} 行第 {exc.colno} 列有误，{reason}',
        'errorCode': 'INVALID_JSON', 'line': exc.lineno, 'column': exc.colno, 'offset': offset,
    }


def _quoted(value):
    return json.dumps(value, ensure_ascii=False).encode('utf-8', errors='backslashreplace').decode('utf-8')


def render(value, indent=2, sort_keys=False):
    """Emit only number tokens validated by json.loads as unquoted text."""
    output = StringIO()
    pretty = indent is not None

    def write(item, level):
        if isinstance(item, _Number):
            output.write(item)
        elif isinstance(item, (dict, list)):
            checkpoint()
            mapping = isinstance(item, dict)
            output.write('{' if mapping else '[')
            if item:
                keys = (sorted(item) if sort_keys else item) if mapping else range(len(item))
                for index, key in enumerate(keys):
                    if index:
                        output.write(',')
                    if pretty:
                        output.write('\n' + ' ' * ((level + 1) * indent))
                    if mapping:
                        output.write(_quoted(key))
                        output.write(': ' if pretty else ':')
                    write(item[key], level + 1)
                if pretty:
                    output.write('\n' + ' ' * (level * indent))
            output.write('}' if mapping else ']')
        else:
            output.write(_quoted(item))

    write(value, 0)
    return output.getvalue()


def _selectors(path):
    path = str(path or '').strip()
    idx = int(path.startswith('$'))
    while idx < len(path):
        if path[idx] == '[':
            idx += 1
            while idx < len(path) and path[idx].isspace():
                idx += 1
            quoted = path.startswith('"', idx)
            if quoted:
                try:
                    token, idx = json.JSONDecoder().raw_decode(path, idx)
                except json.JSONDecodeError as exc:
                    raise ValueError(f'路径第 {idx + 1} 个字符附近的键名无效') from exc
                while idx < len(path) and path[idx].isspace():
                    idx += 1
            else:
                end = path.find(']', idx)
                if end < 0:
                    raise ValueError('查询路径缺少右方括号')
                token = path[idx:end].strip()
                if not token or not re.fullmatch(r'[\w-]+|\*', token):
                    raise ValueError('方括号内可填写下标、* 或双引号包围的键名')
                idx = end
            if not path.startswith(']', idx):
                raise ValueError(f'路径第 {idx + 1} 个字符处缺少右方括号')
            idx += 1
        else:
            if path[idx] == '.':
                idx += 1
            elif idx:
                raise ValueError(f'路径第 {idx + 1} 个字符处缺少点或左方括号')
            start = idx
            while idx < len(path) and path[idx] not in '.[]':
                idx += 1
            token = path[start:idx]
            if not token:
                raise ValueError(f'路径第 {start + 1} 个字符处缺少键名')
            quoted = False
        yield token, not quoted and token == '*', quoted


def query(data, path):
    nodes = [data]
    multiple = False
    for token, wildcard, quoted in _selectors(path):
        checkpoint()
        multiple = multiple or wildcard
        children = []
        for node in nodes:
            if wildcard:
                if isinstance(node, dict):
                    children.extend(node.values())
                elif isinstance(node, list):
                    children.extend(node)
            elif isinstance(node, dict) and token in node:
                children.append(node[token])
            elif isinstance(node, list) and not quoted and re.fullmatch(r'-?[0-9]+', token):
                index = int(token)
                if -len(node) <= index < len(node):
                    children.append(node[index])
                elif not multiple:
                    raise ValueError(f'数组下标 {index} 越界，当前数组有 {len(node)} 项')
            elif not multiple:
                raise ValueError(f'查询路径不存在，无法读取 {token[:80]}')
        nodes = children
    return nodes if multiple else nodes[0]


def _kind(value):
    if isinstance(value, _Number):
        return '数值'
    return {dict: '对象', list: '数组', bool: '布尔值', str: '字符串', type(None): 'null'}[type(value)]


def process_json(options):
    content = options.get('content', '')
    if not isinstance(content, str):
        content = json.dumps(content, allow_nan=False)
    data = load_json(content, preserve_numbers=True)
    action = options.get('operation') or 'format'
    value = query(data, options.get('path', '')) if action == 'query' else data
    details = {}
    if options.get('dryRun'):
        details['kind'] = _kind(value)
        if isinstance(value, (dict, list)):
            details['count'] = len(value)
    if action == 'validate':
        return 'JSON 格式校验通过', {'result': True, **details}
    if action in {'format', 'compress'}:
        indent = options.get('indent', 2)
        if indent is None:
            indent = 2
        if isinstance(indent, bool) or not isinstance(indent, int) or not 0 <= indent <= 8:
            raise ValueError('缩进应为 0 至 8 之间的整数')
        formatted = render(value, None if action == 'compress' else indent, bool(options.get('sortKeys')))
        return ('美化完成' if action == 'format' else '压缩完成'), {'result': formatted, **details}
    if action == 'query':
        formatted = render(value)
        # Preserve workflow result types. The preview uses the original numeric spelling
        # instead of round-tripping through a JavaScript double.
        if options.get('dryRun'):
            details['displayValue'] = value if type(value) is str else formatted
        return '查询完成', {'result': load_json(formatted), **details}
    raise ValueError('未知 JSON 操作')
