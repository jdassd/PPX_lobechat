"""Prepare an offline view of a saved web table and write the exact same selection."""
from __future__ import annotations

import csv
import json
import re
from datetime import datetime
from pathlib import Path

from api.core.context import checkpoint
from api.core.outputs import write_output

_FORMATS = {'excel': 'xlsx', 'xlsx': 'xlsx', 'word': 'docx', 'docx': 'docx', 'csv': 'csv', 'json': 'json'}
_CONTROL = re.compile(r'[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]')


def has_values(rows):
    """A matched container alone is not useful data. Keep zero and False."""
    return any(value is not None and str(value).strip() for row in rows or []
               if isinstance(row, dict) for value in row.values())


def columns_for(rows, columns):
    names = columns or (key for row in rows for key in row)
    return list(dict.fromkeys(str(name) for name in names if str(name).strip()))


def _projection(columns, view):
    chosen = view.get('columns')
    if chosen is None:
        return [(name, name) for name in columns]
    if not isinstance(chosen, list) or not chosen:
        raise ValueError('请至少选择一个导出字段')
    seen, aliases, pairs = set(), set(), []
    for column in chosen:
        if not isinstance(column, dict):
            raise ValueError('导出列配置无效')
        source = column.get('source')
        label = str(column.get('label', source) or '').strip()
        if not label or not isinstance(source, str) or source not in columns:
            raise ValueError('请检查原始字段和列名，列名不能为空')
        if source in seen or label.casefold() in aliases:
            raise ValueError(f'重复选择字段或导出列重名：{label}')
        seen.add(source)
        aliases.add(label.casefold())
        pairs.append((source, label))
    return pairs


def prepare_table(result, view=None, *, window=None):
    """Compute full selection statistics while only retaining the requested preview page."""
    if view is None:
        view = {}
    if not isinstance(view, dict):
        raise ValueError('导出选项必须是对象')
    source_rows = result.get('rows') or []
    columns = columns_for(source_rows, result.get('columns'))
    pairs = _projection(columns, view)
    names = [source for source, _ in pairs]
    labels = [label for _, label in pairs]
    keys = view.get('uniqueBy') or []
    if not isinstance(keys, list) or any(key not in names for key in keys):
        raise ValueError('用于去重的字段必须包含在导出列中')
    key_indexes = [names.index(key) for key in dict.fromkeys(keys)]
    needle = str(view.get('query') or '').strip().casefold()
    trim, remove_blank = bool(view.get('trim')), bool(view.get('removeBlank'))
    seen, output = set(), []
    empty = [0] * len(labels)
    filtered = blank = duplicates = total = 0
    for index, original in enumerate(source_rows):
        if index % 250 == 0:
            checkpoint()
        values = ['' if original.get(key) is None else str(original[key]) for key in names]
        if trim:
            values = [value.strip() for value in values]
        if needle and not any(needle in value.casefold() for value in values):
            filtered += 1
            continue
        if remove_blank and not any(value.strip() for value in values):
            blank += 1
            continue
        if key_indexes:
            key = tuple(values[i] for i in key_indexes)
            if key in seen:
                duplicates += 1
                continue
            seen.add(key)
        for i, value in enumerate(values):
            if not value.strip():
                empty[i] += 1
        if window is None or window[0] <= total < window[1]:
            output.append(dict(zip(labels, values, strict=False)))
        total += 1
    return {
        'columns': labels, 'rows': output, 'sourceCount': len(source_rows), 'total': total,
        'filtered': filtered, 'blank': blank, 'duplicates': duplicates,
        'profiles': [{'source': source, 'label': label, 'empty': empty[i]} for i, (source, label) in enumerate(pairs)],
    }


def _destination(options):
    fmt = _FORMATS.get(str(options.get('format') or 'excel').lower())
    if not fmt:
        raise ValueError('请选择 Excel、Word、CSV 或 JSON')
    directory = Path(options.get('outputDir') or Path.home()).expanduser().resolve()
    name = str(options.get('fileName') or '').strip() or f'webauto_{datetime.now():%Y%m%d_%H%M%S}'
    if Path(name).suffix.lower().lstrip('.') in _FORMATS.values():
        name = Path(name).stem
    if not name.strip(' .') or re.search(r'[<>:"/\\|?*\x00-\x1f]', name) or name.endswith(('.', ' ')):
        raise ValueError('文件名不能包含目录、控制符或文件名保留字符')
    return directory / f'{name}.{fmt}'


def _csv_text(value):
    return "'" + value if value.lstrip(' \t\r\n\ufeff').startswith(('=', '+', '-', '@', '＝', '＋', '－', '＠')) else value


def _office_text(value):
    if _CONTROL.search(value):
        raise ValueError('字段含 Office 不支持的控制符，请改用 JSON 导出完整数据')
    return value


def _write_excel(target, rows, columns):
    from openpyxl import Workbook
    from openpyxl.cell import WriteOnlyCell
    from openpyxl.styles import Font, PatternFill
    from openpyxl.utils import get_column_letter

    from api.core.excel_cells import close_stream

    if len(rows) > 1048575 or len(columns) > 16384:
        raise ValueError('数据超出单张 Excel 表的容量，请缩小筛选范围或改用 CSV')
    workbook = Workbook(write_only=True)
    sheet = workbook.create_sheet('采集结果')
    sheet.freeze_panes = 'A2'
    sheet.auto_filter.ref = f'A1:{get_column_letter(len(columns))}{len(rows) + 1}'
    bold = Font(bold=True, color='FFFFFF')
    fill = PatternFill('solid', fgColor='22665B')
    for index, name in enumerate(columns, 1):
        sample = [name, *(str(row.get(name, '')) for row in rows[:100])]
        width = max(len(value.encode('utf-8')) for value in sample)
        sheet.column_dimensions[get_column_letter(index)].width = min(55, max(12, width + 2))

    def cell(value, header=False):
        text = _office_text(str(value))
        if len(text) > 32767:
            raise ValueError('单元格超过 Excel 的文本长度限制，请改用 CSV 或 JSON 保留全文')
        item = WriteOnlyCell(sheet, value=text)
        item.data_type = 's'
        if header:
            item.font, item.fill = bold, fill
        return item

    try:
        sheet.append([cell(name, True) for name in columns])
        for index, row in enumerate(rows):
            if index % 250 == 0:
                checkpoint()
            sheet.append([cell(row.get(name, '')) for name in columns])
        workbook.save(str(target))
    finally:
        close_stream(workbook)


def _write_word(target, rows, columns):
    from docx import Document
    from docx.enum.section import WD_ORIENT
    from docx.oxml import OxmlElement

    if len(columns) > 63:
        raise ValueError('Word 表格列数过多，请减少导出字段或改用 Excel')
    document = Document()
    if len(columns) > 5:
        section = document.sections[0]
        section.orientation = WD_ORIENT.LANDSCAPE
        section.page_width, section.page_height = section.page_height, section.page_width
    table = document.add_table(rows=1, cols=len(columns))
    table.style = 'Table Grid'
    header = table.rows[0]
    header._tr.get_or_add_trPr().append(OxmlElement('w:tblHeader'))
    for cell, name in zip(header.cells, columns, strict=False):
        cell.paragraphs[0].add_run(_office_text(name)).bold = True
    for index, row in enumerate(rows):
        if index % 100 == 0:
            checkpoint()
        for cell, name in zip(table.add_row().cells, columns, strict=False):
            cell.text = _office_text(str(row.get(name, '')))
    document.save(str(target))


def export_table(rows, columns, options):
    if not options:
        return ''
    if not rows:
        raise ValueError('当前筛选没有可导出数据')
    columns = columns_for(rows, columns)
    if not columns:
        raise ValueError('没有可导出的列')
    destination = _destination(options)

    def writer(target):
        checkpoint()
        if destination.suffix == '.csv':
            with target.open('w', encoding='utf-8-sig', newline='') as stream:
                csv_writer = csv.writer(stream, quoting=csv.QUOTE_ALL)
                csv_writer.writerow([_csv_text(name) for name in columns])
                for index, row in enumerate(rows):
                    if index % 250 == 0:
                        checkpoint()
                    csv_writer.writerow([_csv_text(str(row.get(key, ''))) for key in columns])
        elif destination.suffix == '.json':
            with target.open('w', encoding='utf-8') as stream:
                json.dump(rows, stream, ensure_ascii=False, indent=2)
        elif destination.suffix == '.docx':
            _write_word(target, rows, columns)
        else:
            _write_excel(target, rows, columns)

    return str(write_output(destination, writer))
