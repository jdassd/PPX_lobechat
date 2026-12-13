"""Detect Word table cuts that would discard a vertical merge's source text."""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass

from docx.oxml.ns import qn

from api.core.context import checkpoint

_TABLE, _ROW, _CELL = (qn(tag) for tag in ('w:tbl', 'w:tr', 'w:tc'))
_VAL, _MERGE, _TEXT = (qn(tag) for tag in ('w:val', 'w:vMerge', 'w:t'))
_ROW_PARTS = {_CELL, qn('w:trPr'), qn('w:tblPrEx')}
_HIDDEN = {qn(tag) for tag in ('w:vanish', 'w:webHidden', 'w:specVanish')}


@dataclass(frozen=True)
class _Start:
    index: int
    row: int
    has_text: bool


@dataclass(frozen=True)
class _Continuation:
    table: int
    row: int
    start: _Start | None
    blank: bool


def _plain_text(cell):
    # Only definite source text can block a cut. A picture, field, revision or
    # nested table alone warrants a reminder rather than a layout assumption.
    for paragraph in cell.findall(qn('w:p')):
        if next(paragraph.iter(qn('w:fldChar')), None) is not None:
            continue
        for run in paragraph.findall(qn('w:r')):
            if any(node.tag in _HIDDEN for node in run.iter()):
                continue
            if any((node.text or '').strip() for node in run.findall(_TEXT)):
                return True
    return False


def _grid(row):
    """Match the exact source grid interval, including horizontally spanned cells."""
    if any(node.tag not in _ROW_PARTS for node in row):
        return None
    before = row.find(qn('w:trPr') + '/' + qn('w:gridBefore'))
    try:
        column = int(before.get(_VAL, '')) if before is not None else 0
        cells = []
        for cell in row.findall(_CELL):
            if any(cell.find(qn('w:tcPr') + '/' + qn(tag)) is not None for tag in ('w:hMerge', 'w:cellMerge')):
                return None
            span = cell.find(qn('w:tcPr') + '/' + qn('w:gridSpan'))
            width = int(span.get(_VAL, '')) if span is not None else 1
            if column < 0 or width < 1:
                return None
            merge = cell.find(qn('w:tcPr') + '/' + _MERGE)
            if merge is not None:
                cells.append(((column, width), cell, merge.get(_VAL, 'continue')))
            column += width
        return cells
    except ValueError:
        return None


def vertical_joins(blocks, is_header):
    """Collect source row numbers before the pagination runs add marker text."""
    tables = defaultdict(list)
    for index, block in enumerate(blocks):
        if block.tag == _ROW:
            tables[block.getparent()].append((index, block))
    if not tables:
        return {}
    body = next(iter(tables)).getparent()
    joins = defaultdict(list)
    for table, element in enumerate(body.findall(_TABLE), 1):
        rows = tables.get(element)
        if not rows or next(element.iter(_MERGE), None) is None:
            continue
        headers = {index for index, row in rows if is_header(row)}
        previous = {}
        for number, (index, row) in enumerate(rows, 1):
            checkpoint()
            cells = _grid(row)
            if cells is None:
                if number > 1 and any(node.get(_VAL) != 'restart' for node in row.iter(_MERGE)):
                    joins[index].append(_Continuation(table, number, None, False))
                previous = {}
                continue
            current = {}
            for interval, cell, mode in cells:
                if mode == 'restart':
                    current[interval] = _Start(index, number, _plain_text(cell))
                    continue
                start = previous.get(interval) if mode == 'continue' else None
                if start:
                    current[interval] = start
                # The existing writer reinstates marked header rows for any
                # retained part of their table. Those starts cannot be lost.
                if number == 1 or (start and start.index in headers):
                    continue
                blank = not any((node.text or '').strip() for node in cell.iter(_TEXT))
                joins[index].append(_Continuation(table, number, start, blank))
            previous = current
    return joins


def check_table_cut(joins, indices, spans=None, part=None):
    """Return a location-only warning for ambiguous joins, reject proven text loss."""
    if not joins:
        return ''
    selected = set(indices)
    warning = ''
    for index in indices:
        if index - 1 in selected:
            continue
        for join in joins.get(index, ()):
            start = join.start
            if start and start.index in selected:
                continue
            location = f'第 {part} 份，' if part else ''
            location += f'原第 {spans[index][0]} 页' if spans else f'原内容块 {index + 1}'
            location += f'，第 {join.table} 个表格第 {join.row} 行'
            if start and start.has_text and join.blank:
                required = f'该表第 {start.row}–{join.row} 行'
                if spans:
                    begin, end = spans[start.index][0], spans[index][1]
                    required += f'（原第 {begin}–{end} 页）'
                else:
                    required += f'（内容块 {start.index + 1}–{index + 1}）'
                raise ValueError(f'{location} 从纵向合并的续行开始，会丢失首格文字。请调整范围，将{required}放入同一份文档')
            if not warning:
                warning = f'{location} 可能与上行合并，请对照原表核对该行内容。'
    return warning
