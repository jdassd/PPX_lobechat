"""Align OCR fragments, retain cell provenance, and export the reviewed grid."""
from __future__ import annotations

import csv
import json
import math
import re
import statistics
import unicodedata

from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill
from openpyxl.utils.cell import get_column_letter

from api.core.context import checkpoint
from api.core.excel_cells import close_stream, report_cell, validate_cell_text
from api.core.ocr_review import normalized_box, output_path, rotation, score_of
from api.core.outputs import atomic_output, write_output

_REVIEW_FILL = PatternFill('solid', fgColor='FFE39B')
_REVIEW_HEADER = Font(bold=True, color='553500')


class TableDataError(ValueError):
    """A grid validation message safe to show without disclosing cell contents."""


def has_content(item):
    return any(value is not None and str(value).strip() for row in item['rows'] for value in row)


def review_columns(positions):
    """Group one-based review coordinates without matching on repeated text."""
    pending = {}
    for line, column in positions:
        pending.setdefault(line, []).append(column)
    return pending


def mark_review_cells(cells, columns, heading=False):
    for column in columns:
        cell = cells[column - 1]
        cell.fill = _REVIEW_FILL
        if heading:
            cell.font = _REVIEW_HEADER


def _fragments(lines):
    for line in lines:
        points = normalized_box(line.get('box'))
        value = line.get('text')
        text = '' if value is None else str(value).strip()
        if not points or not text:
            continue
        xs, ys = zip(*points, strict=False)
        x0, y0, x1, y1 = min(xs), min(ys), max(xs), max(ys)
        if x1 <= x0 or y1 <= y0:
            continue
        yield {
            'text': text, 'score': score_of(line.get('score')), 'low': bool(line.get('lowConfidence')),
            'x0': x0, 'x1': x1, 'cx': (x0 + x1) / 2, 'cy': (y0 + y1) / 2, 'y0': y0, 'y1': y1,
        }


def _column_distance(anchor, cell, automatic):
    left = abs(anchor['x0'] - cell['x0'])
    if not automatic:
        return left
    # In a number column the right edge is often far more stable than the left.
    return min(left, abs(anchor['x1'] - cell['x1']), abs(anchor['cx'] - cell['cx']))


def _align(rows, tolerance, automatic, column_limit):
    anchors = []
    for row in sorted(rows, key=lambda group: len(group['cells']), reverse=True):
        checkpoint()
        previous = None
        for offset, cell in enumerate(row['cells']):
            if offset and offset % 128 == 0:
                checkpoint()
            best, distance = None, float('inf')
            for anchor in anchors:
                if previous and (anchor['cx'] < previous['cx'] or (automatic and anchor is previous)):
                    continue
                delta = _column_distance(anchor, cell, automatic)
                if delta <= tolerance and delta < distance:
                    best, distance = anchor, delta
            if best is None:
                # The number of anchors only increases. Stop before allocating
                # a sparse matrix or scanning all the remaining fragments.
                if len(anchors) >= column_limit:
                    return len(anchors) + 1
                best = {'x0': 0, 'x1': 0, 'cx': 0, 'count': 0}
                anchors.append(best)
            best['count'] += 1
            for key in ('x0', 'x1', 'cx'):
                best[key] += (cell[key] - best[key]) / best['count']
            cell['anchor'] = previous = best
    for index, anchor in enumerate(sorted(anchors, key=lambda item: item['cx'])):
        anchor['column'] = index
    return len(anchors)


def reconstruct_table(item, tolerance, *, max_columns=16384, max_cells=2_000_000):
    fragments = list(_fragments(item['lines']))
    result = {key: item[key] for key in ('page', 'rotation', 'width', 'height')}
    result.update(rows=[], cells=[], uncertain=[], pendingCells=[], unplaced=len(item['lines']) - len(fragments))
    if not fragments:
        return result
    median = statistics.median(cell['y1'] - cell['y0'] for cell in fragments)
    grouped = []
    for cell in sorted(fragments, key=lambda entry: (entry['cy'], entry['x0'])):
        if not grouped or cell['cy'] - grouped[-1]['cy'] > max(3, median * 0.6):
            grouped.append({'cy': cell['cy'], 'cells': []})
        row = grouped[-1]
        row['cells'].append(cell)
        row['cy'] += (cell['cy'] - row['cy']) / len(row['cells'])
    for row in grouped:
        row['cells'].sort(key=lambda cell: cell['x0'])
    default = max(8, min(item['width'] * 0.035, median * 1.8))
    column_limit = min(max_columns, max_cells // len(grouped))
    count = _align(grouped, tolerance or default, not tolerance, column_limit)
    if count > column_limit:
        raise TableDataError(f'第 {item["page"]} 页识别网格过大，请增大列对齐容差或裁剪表格区域')
    for row_number, group in enumerate(grouped, 1):
        if row_number % 128 == 0:
            checkpoint()
        cells = {}
        for part in group['cells']:
            cells.setdefault(part['anchor']['column'], []).append(part)
        values = [''] * count
        for column, pieces in cells.items():
            values[column] = ' '.join(piece['text'] for piece in pieces)
            low = any(piece['low'] for piece in pieces)
            if low:
                result['uncertain'].append(values[column])
                result['pendingCells'].append([row_number, column + 1])
            result['cells'].append({
                'row': row_number, 'column': column + 1, 'score': min(piece['score'] for piece in pieces),
                'lowConfidence': low,
                'box': [
                    [min(piece['x0'] for piece in pieces), min(piece['y0'] for piece in pieces)],
                    [max(piece['x1'] for piece in pieces), max(piece['y1'] for piece in pieces)],
                ],
            })
        result['rows'].append(values)
    return result


def _review_positions(item, table):
    # Older edits include only text. Do not guess its location when several
    # cells have the same value. New edits send positions in the final grid.
    if 'pendingCells' not in item:
        return
    positions = item['pendingCells']
    rows = table['rows']
    if not isinstance(positions, list):
        raise ValueError('待核对位置应为行列坐标列表')
    seen, texts = set(), []
    for pair in positions:
        if not isinstance(pair, list) or len(pair) != 2 or any(type(value) is not int for value in pair):
            raise ValueError('待核对位置必须包含行号和列号')
        row, column = pair
        if not 1 <= row <= len(rows) or not 1 <= column <= len(rows[row - 1]) or (row, column) in seen:
            raise ValueError(f'第 {table["page"]} 页的待核对位置越界或重复，请检查当前表格')
        value = rows[row - 1][column - 1]
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f'第 {table["page"]} 页的待核对位置没有识别文字，请检查当前表格')
        texts.append(value)
        seen.add((row, column))
    if 'uncertain' in item and texts != table['uncertain']:
        raise ValueError(f'第 {table["page"]} 页的待核对位置与文字不一致，请重新导出当前表格')
    table.update(pendingCells=positions, uncertain=texts)


def checked_tables(raw, expected=None):
    if not isinstance(raw, list) or not raw or len(raw) > 10000:
        raise ValueError('表格页数据格式无效，请重新识别')
    tables, seen = [], set()
    for index, item in enumerate(raw, 1):
        checkpoint()
        if not isinstance(item, dict) or not isinstance(item.get('rows'), list):
            raise ValueError('每页必须包含表格行')
        number = item.get('page', index)
        if type(number) is not int or number < 1 or number in seen:
            raise ValueError('表格页码应为不重复的正整数')
        seen.add(number)
        for row in item['rows']:
            if not isinstance(row, list) or any(not isinstance(value, (str, int, float, bool, type(None))) for value in row):
                raise ValueError('表格单元格必须为文本或数值')
            if any(isinstance(value, float) and not math.isfinite(value) for value in row):
                raise ValueError('表格中存在无法保存的数值')
        uncertain = item.get('uncertain') or []
        if not isinstance(uncertain, list) or any(not isinstance(value, str) for value in uncertain):
            raise ValueError('待核对单元格应为文字列表')
        unplaced = item.get('unplaced', 0)
        if type(unplaced) is not int or unplaced < 0:
            raise ValueError('未定位文字段数必须为非负整数')
        table = {'page': number, 'rotation': rotation(item.get('rotation')), 'rows': item['rows'],
                 'uncertain': uncertain, 'unplaced': unplaced}
        _review_positions(item, table)
        tables.append(table)
    if expected is not None and [item['page'] for item in tables] != [number + 1 for number in expected]:
        raise ValueError('校对表格与所选页码不一致，请重新识别')
    return tables


def _check_xlsx(tables):
    for item in tables:
        if len(item['rows']) > 1048576:
            raise ValueError(f'第 {item["page"]} 页超过 Excel 行数限制')
        for line, row in enumerate(item['rows'], 1):
            if line % 500 == 0:
                checkpoint()
            if len(row) > 16384:
                raise ValueError(f'第 {item["page"]} 页超过 Excel 列数限制')
            for index, value in enumerate(row, 1):
                validate_cell_text(value, f'第 {item["page"]} 页 {get_column_letter(index)}{line}')


def _save_xlsx(target, tables, header):
    book = Workbook(write_only=True)
    try:
        for item in tables:
            checkpoint()
            sheet = book.create_sheet(title=f'第{item["page"]}页')
            rows = item['rows']
            pending = review_columns(item.get('pendingCells', []))
            widths = {}
            for row in rows:
                checkpoint()
                for index, value in enumerate(row, 1):
                    text = '' if value is None else str(value)
                    length = sum(2 if unicodedata.east_asian_width(ch) in 'WF' else 1 for ch in text[:60])
                    widths[index] = min(60, max(widths.get(index, 10), length + 2))
            for index, width in widths.items():
                sheet.column_dimensions[get_column_letter(index)].width = width
            if header and widths:
                sheet.freeze_panes = 'A2'
                if len(rows) > 1:
                    sheet.auto_filter.ref = f'A1:{get_column_letter(len(widths))}{len(rows)}'
            for index, row in enumerate(rows, 1):
                checkpoint()
                cells = [report_cell(sheet, value, header and index == 1) for value in row]
                for cell, value in zip(cells, row, strict=False):
                    if isinstance(value, str):
                        cell.number_format = '@'
                mark_review_cells(cells, pending.get(index, ()), header and index == 1)
                sheet.append(cells)
            sheet.close()
        return write_output(target, book.save)
    finally:
        close_stream(book)


def _csv_value(value):
    if not isinstance(value, str):
        return value
    stripped = value.lstrip()
    if stripped.startswith(('=', '+', '-', '@')) and not re.fullmatch(r'[+-](?:\d+\.?\d*|\.\d+)(?:[Ee][+-]?\d+)?', stripped):
        return "'" + value
    return value


def export_tables(source, options, tables, output_format):
    outputs = []
    protected = 0
    if output_format in {'xlsx', 'all'}:
        _check_xlsx(tables)
    if output_format in {'csv', 'all'}:
        for item in tables:
            checkpoint()
            if not has_content(item):
                continue
            suffix = f'_p{item["page"]}' if len(tables) > 1 else ''
            target = output_path(source, options, 'table', '.csv', suffix)
            with atomic_output(target) as (temporary, final):
                with temporary.open('w', encoding='utf-8-sig', newline='') as stream:
                    writer = csv.writer(stream)
                    for row in item['rows']:
                        checkpoint()
                        values = [_csv_value(value) for value in row] if options.get('safeCsv', True) else row
                        protected += sum(left != right for left, right in zip(values, row, strict=False))
                        writer.writerow(values)
            outputs.append(str(final))
    if output_format in {'xlsx', 'all'}:
        target = output_path(source, options, 'table', '.xlsx')
        outputs.append(str(_save_xlsx(target, tables, bool(options.get('firstRowHeader')))))
    if output_format in {'json', 'all'}:
        target = output_path(source, options, 'table', '.json')
        data = [{key: item[key] for key in ('page', 'rotation', 'rows', 'uncertain', 'pendingCells') if key in item}
                for item in tables]
        target = write_output(target, lambda path: path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8'))
        outputs.append(str(target))
    return outputs, protected
