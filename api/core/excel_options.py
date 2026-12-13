"""Spreadsheet options shared by read-only workflow checks and workbook operations."""
from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation


def header_row_number(value, default=1):
    if value is None or value == '':
        return default
    try:
        number = Decimal(str(value))
        if number.is_finite() and 1 <= number <= 1_048_576 and number == int(number):
            return int(number)
    except (InvalidOperation, ValueError):
        pass
    raise ValueError('表头行必须是 1 到 1048576 之间的整数')


def comparison_columns(raw):
    if not raw:
        return []
    if isinstance(raw, str):
        raw = re.split(r'[,，|]', raw)
    if not isinstance(raw, (list, tuple)) or any(not isinstance(item, str) for item in raw):
        raise ValueError('请选择有效的字段列表')
    return list(dict.fromkeys(item.strip() for item in raw if item.strip()))


def comparison_issue(mode, keys, fields):
    """None for a column list means its workflow binding has not been resolved yet."""
    if mode not in ('fields', 'keys', 'legacy'):
        return 'compareMode', '请选择有效的核对方式'
    if mode != 'legacy' and keys == []:
        return 'keyColumns', '请指定至少一个主键字段'
    if mode == 'keys' and fields:
        return 'compareColumns', '仅核对主键时请清空比对字段，或改为比较字段内容'
    if keys and fields and set(keys) & set(fields):
        return 'compareColumns', '比对字段不能与主键字段重复'
    return None
