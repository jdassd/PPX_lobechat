"""Column quality statistics and their Excel report share one definition of a finding."""
from __future__ import annotations

import math
import re
from collections import Counter
from datetime import datetime

from openpyxl import Workbook
from openpyxl.utils.cell import get_column_letter

from api.core.context import checkpoint
from api.core.excel_cells import close_stream, report_cell, row_number
from api.core.outputs import write_output


def _number(value):
    if ',' in value and not re.fullmatch(r'[+-]?\d{1,3}(,\d{3})+(\.\d+)?', value):
        return None
    try:
        number = float(value.replace(',', ''))
    except (ValueError, OverflowError):
        return None
    return number if math.isfinite(number) else None


def _example(target, row, column, cell):
    if len(target) >= 5:
        return
    address = cell.get('coordinate')
    if not address:
        line = row_number(row)
        address = f'{get_column_letter(column)}{line}' if line else ''
    if address:
        target.append(address)


def profile_column(records, field, column):
    values = Counter()
    numbers, samples, blanks_at, errors_at, spaces_at = [], [], [], [], []
    blanks = errors = spaces = formulas = 0
    total = len(records)
    for index, row in enumerate(records):
        if index % 500 == 0:
            checkpoint()
        cell = row['_cells'].get(field, {})
        if cell.get('type') == 'e':
            errors += 1
            _example(errors_at, row, column, cell)
            continue
        if cell.get('type') == 'f':
            formulas += 1
        raw = row.get(field)
        value = str(raw).strip() if raw is not None else ''
        if not value:
            blanks += 1
            _example(blanks_at, row, column, cell)
            continue
        if isinstance(raw, str) and raw != value:
            spaces += 1
            _example(spaces_at, row, column, cell)
        values[value] += 1
        if len(samples) < 5:
            samples.append(value[:256])
        number = _number(value)
        if number is not None:
            numbers.append(number)
    valid = total - blanks - errors
    numeric = {}
    if numbers:
        numeric = {'min': min(numbers), 'max': max(numbers),
                   'avg': round(math.fsum(number / len(numbers) for number in numbers), 4)}
    return {
        'field': field, 'type': 'number' if valid and len(numbers) >= 0.6 * valid else 'text',
        # Preserve the original "unique" contract as a distinct count for saved workflows.
        'unique': len(values), 'distinctCount': len(values),
        'singleCount': sum(count == 1 for count in values.values()), 'duplicateRows': valid - len(values),
        'valid': valid, 'blanks': blanks, 'errors': errors, 'spaces': spaces, 'formulas': formulas,
        'blankRatio': round(blanks / total, 4) if total else 0,
        'blankCells': blanks_at, 'errorCells': errors_at, 'spaceCells': spaces_at,
        'topValues': [{'value': text[:256], 'count': count, 'ratio': round(count / total, 4)}
                      for text, count in values.most_common(5)],
        'numeric': numeric, 'samples': samples,
    }


def _findings(profile, total, threshold):
    if profile['errors']:
        yield ('错误', f'Excel 错误值 {profile["errors"]} 个', profile['errorCells'], '核对原值或公式，请勿将错误值作为普通文本处理')
    if profile['blanks'] and profile['blanks'] / total >= threshold:
        yield ('警告', f'空值率 {profile["blanks"] / total:.2%}', profile['blankCells'], '核对缺失原因，决定是否需要补齐')
    if profile['spaces']:
        yield ('提示', f'首尾空白 {profile["spaces"]} 个', profile['spaceCells'], '可在清洗与处理中去除首尾空格')
    if profile['duplicateRows'] and profile['distinctCount'] == 1:
        yield ('提示', '有效数据仅有一个不同值', [], '确认该字段是否为固定值')


def save_quality_report(destination, source, summary, profiles, threshold):
    book = Workbook(write_only=True)

    def table(name, headers, widths):
        sheet = book.create_sheet(name)
        sheet.freeze_panes = 'A2'
        for index, width in enumerate(widths, 1):
            sheet.column_dimensions[get_column_letter(index)].width = width
        sheet.append([report_cell(sheet, value, True) for value in headers])
        return sheet

    def append(sheet, values):
        sheet.append([report_cell(sheet, value) for value in values])

    try:
        overview = table('质量概览', ['指标', '值'], [26, 76])
        details = table('字段画像', [
            '字段', '推断类型', '有效值', '不同值', '仅出现一次', '重复多余行', '空值', '空值率', '错误值',
            '首尾空白', '保留的公式', '最小值', '最大值', '平均值', '高频值（前 5）',
        ], [24, 14, 12, 12, 16, 16, 12, 12, 12, 12, 16, 18, 18, 18, 60])
        issues = table('质量问题', ['级别', '字段', '问题', '源工作表示例（前 5 处）', '建议'], [12, 24, 28, 36, 60])
        for metric, value in [
            ('文件', source.name), ('工作表', summary['sheet']), ('表头所在行', summary['headerRow']),
            ('数据行数', summary['totalRows']), ('质检字段数', summary['columns']),
            ('公式处理', '缓存值' if summary['formulaPolicy'] == 'values' else '公式文本'),
            ('空值警告阈值', f'{threshold:.2%}'), ('错误单元格', summary['errorCount']),
            ('统计口径', '忽略整行空白。不同值按去除首尾空白后的文本统计，不含空值和 Excel 错误值。'),
            ('重复多余行', '有效值数量减去不同值数量。仅作为字段分布参考，不直接删除数据。'),
            ('生成时间', datetime.now().strftime('%Y-%m-%d %H:%M:%S')),
        ]:
            append(overview, [metric, value])
        count = 0
        for profile in profiles:
            checkpoint()
            numeric = profile['numeric']
            examples = '、'.join(f'{item["value"]} ({item["count"]})' for item in profile['topValues'])
            values = [
                profile['field'], '数值' if profile['type'] == 'number' else '文本', profile['valid'],
                profile['distinctCount'], profile['singleCount'], profile['duplicateRows'], profile['blanks'],
                profile['blankRatio'], profile['errors'], profile['spaces'], profile['formulas'], numeric.get('min'), numeric.get('max'),
                numeric.get('avg'), examples,
            ]
            cells = [report_cell(details, value) for value in values]
            cells[7].number_format = '0.00%'
            details.append(cells)
            for level, problem, cells, suggestion in _findings(profile, summary['totalRows'], threshold):
                append(issues, [level, profile['field'], problem, '、'.join(cells), suggestion])
                count += 1
        append(overview, ['质量问题条数', count])
        details.auto_filter.ref = f'A1:O{len(profiles) + 1}'
        if count:
            issues.auto_filter.ref = f'A1:E{count + 1}'
        return write_output(destination, book.save), count
    finally:
        close_stream(book)
