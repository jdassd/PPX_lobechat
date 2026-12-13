"""Key-based, row-addressable reconciliation. Preview and export run the same comparison."""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path

from openpyxl import Workbook
from openpyxl.utils.cell import get_column_letter

from api.core.context import checkpoint
from api.core.excel_cells import close_stream, display_value, report_cell, row_number, validate_cell_text
from api.core.excel_options import comparison_columns, comparison_issue
from api.core.outputs import write_output


@dataclass
class Sheet:
    path: Path
    name: str
    schema: list
    records: list
    header_row: int


def _pair_columns(base, other, options):
    # Older operations did not record a mode. Keep their first-match default
    # while requiring an explicit key and a meaningful scope in new workflows.
    mode = options.get('compareMode', 'legacy')
    keys = comparison_columns(options.get('keyColumns'))
    fields = comparison_columns(options.get('compareColumns'))
    issue = comparison_issue(mode, keys, fields)
    if issue:
        raise ValueError(issue[1])
    mapping = options.get('fieldMapping') or {}
    if not isinstance(mapping, dict):
        raise ValueError('字段对应必须是从主表字段到对照表字段的映射')
    # Explicit pairs take precedence over automatic same-name matches.
    base_set, other_set = set(base), set(other)
    used = set()
    for left, right in mapping.items():
        if left not in base_set or not isinstance(right, str) or (right and right not in other_set):
            raise ValueError(f'字段对应无效，请检查“{left}”与“{right}”')
        if right:
            if right in used:
                raise ValueError(f'对照表字段“{right}”只能对应一个主表字段')
            used.add(right)
    pairs = {}
    for left in base:
        if left in mapping:
            if mapping[left]:
                pairs[left] = mapping[left]
        elif left in other_set and left not in used:
            pairs[left] = left
    if not pairs:
        raise ValueError('没有可匹配的列，请先设置主表与对照表的字段对应')
    if not keys:
        keys = [next(iter(pairs))]
    if not fields and mode != 'keys':
        fields = [column for column in pairs if column not in keys]
    for column in keys + fields:
        if column not in pairs:
            raise ValueError(f'“{column}”没有对应的对照表字段，请检查字段对应')
    if set(fields) & set(keys):
        raise ValueError('比对字段不能与主键字段重复')
    if mode == 'fields' and not fields:
        raise ValueError('除主键外没有可比对的字段，请补充字段对应，或明确选择仅核对主键是否存在')
    return pairs, keys, fields


def _text(value):
    if value is None:
        return ''
    return str(value)


def _normalize(value, options):
    # Excel can store the same integral number as 1 or 1.0. Preserve text IDs such as "001".
    text = str(int(value)) if isinstance(value, float) and value.is_integer() else _text(value)
    if options.get('trimText', True):
        text = text.strip()
    if options.get('ignoreCase'):
        text = text.casefold()
    return text


def _special(row, column):
    # In a workbook, an actual #N/A error and the literal text "#N/A" are
    # different, as are a formula and a string beginning with the same "=".
    kind = row['_cells'].get(column, {}).get('type')
    return kind if kind in {'e', 'f'} else ''


def _display(row, column):
    return _text(display_value(row.get(column), row['_cells'].get(column, {})))


def _type_label(row, column):
    value = row.get(column)
    if _special(row, column) == 'f':
        return '公式'
    if _special(row, column) == 'e':
        return '错误值'
    if value is None or value == '':
        return '空值'
    if isinstance(value, bool):
        return '布尔值'
    if isinstance(value, (int, float)):
        return '数字' if _display(row, column) == _text(value) else f'数字（原值 {value}）'
    return '文本' if isinstance(value, str) else '日期或时间'


def _key_label(row, columns):
    parts = []
    for column in columns:
        displayed = _display(row, column)
        if displayed != _text(row.get(column)):
            displayed += f'（原值 {row[column]}）'
        parts.append(displayed)
    label = ' | '.join(parts)
    validate_cell_text(label, f'第 {row_number(row)} 行的组合主键')
    return label


def _same(left, right, options, tolerance):
    if type(left) in (int, float) and type(right) in (int, float):
        return abs(Decimal(str(left)) - Decimal(str(right))) <= tolerance
    return _normalize(left, options) == _normalize(right, options)


def _key(row, columns, options):
    return tuple((_special(row, column), _normalize(row.get(column), options)) for column in columns)


def _key_issue(row, key, columns):
    if not all(part.strip() for _, part in key):
        return '主键不完整'
    if any(row['_cells'].get(column, {}).get('type') == 'e' for column in columns):
        return '主键包含 Excel 错误值'
    return ''


def _index(sheet, columns, options, *, retain_rows=False):
    counts = Counter()
    first = {}
    for record in sheet.records:
        checkpoint()
        key = _key(record, columns, options)
        if not _key_issue(record, key, columns):
            counts[key] += 1
            if retain_rows:
                first.setdefault(key, record)
    return counts, first


def _clip(value, length=512):
    return value[:length] + '…' if isinstance(value, str) and len(value) > length else value


class _Report:
    """Stream large detail tables, rolling over at Excel's physical sheet limit."""

    def __init__(self, destination):
        self.destination = destination
        self.book = Workbook(write_only=True) if destination else None
        self.tables = {}

    def __enter__(self):
        return self

    def __exit__(self, *_):
        if not self.book:
            return
        close_stream(self.book)

    def start(self, name, headers, widths=()):
        if len(headers) > 16384:
            raise ValueError('报告列数超出 Excel 工作表限制，请先删除多余列')
        if not self.book:
            return
        sheet = self.book.create_sheet(name)
        sheet.freeze_panes = 'A2'
        sheet.sheet_format.defaultColWidth = 20
        for index, width in enumerate(widths, 1):
            sheet.column_dimensions[get_column_letter(index)].width = width
        sheet.append([report_cell(sheet, value, True) for value in headers])
        self.tables[name] = (sheet, headers, widths, 1)

    def append(self, name, values):
        if not self.book:
            return
        sheet, headers, widths, count = self.tables[name]
        if count >= 1048576:
            sheet.auto_filter.ref = f'A1:{get_column_letter(len(headers))}{count}'
            self.start(name, headers, widths)
            sheet, headers, widths, count = self.tables[name]
        sheet.append([report_cell(sheet, value) for value in values])
        self.tables[name] = (sheet, headers, widths, count + 1)

    def save(self):
        for sheet, headers, _, count in self.tables.values():
            if count > 1:
                sheet.auto_filter.ref = f'A1:{get_column_letter(len(headers))}{count}'
        return write_output(self.destination, self.book.save)


def compare_sheets(base: Sheet, other: Sheet, options: dict, destination: Path | None = None):
    pairs, keys, fields = _pair_columns(base.schema, other.schema, options)
    key_names = '、'.join(keys)
    validate_cell_text(key_names, '核对概览中的主键列名')
    try:
        tolerance = Decimal(str(options.get('numberTolerance') or 0))
    except InvalidOperation as exc:
        raise ValueError('数值容差必须是非负数') from exc
    if not tolerance.is_finite() or tolerance < 0:
        raise ValueError('数值容差必须是非负数')
    other_keys = [pairs[key] for key in keys]
    base_counts, _ = _index(base, keys, options)
    other_counts, right_index = _index(other, other_keys, options, retain_rows=True)
    ignored_base = [column for column in base.schema if column not in pairs]
    matched_columns = set(pairs.values())
    ignored_other = [column for column in other.schema if column not in matched_columns]
    summary = {
        'baseSheet': base.name, 'compareSheet': other.name,
        'baseInputRows': len(base.records), 'compareInputRows': len(other.records),
        'baseRows': 0, 'compareRows': 0, 'unchangedRows': 0, 'modifiedRows': 0,
        'diffCells': 0, 'missingRows': 0, 'addedRows': 0, 'unresolvedRows': 0,
        'unresolvedBaseRows': 0, 'unresolvedCompareRows': 0,
        'duplicateBaseKeys': sum(count - 1 for count in base_counts.values()),
        'duplicateCompareKeys': sum(count - 1 for count in other_counts.values()),
        'keyColumns': keys, 'compareColumns': fields, 'fieldMapping': pairs,
        'compareMode': 'fields' if fields else 'keys',
        'unmappedBase': ignored_base, 'unmappedCompare': ignored_other,
    }
    result = {
        'code': 0, 'summary': summary, 'diffs': [], 'unresolvedSample': [],
        'missingSample': [], 'addedSample': [], 'missingRowsSample': [], 'addedRowsSample': [],
        'dryRun': destination is None,
    }
    with _Report(destination) as report:
        report.start('核对概览', ['指标', '结果'], [28, 65])
        report.start('差异明细', ['主键值', '差异字段', '主表值', '对照表值', '主表行号', '对照表行号', '对照字段',
                               '主表值类型', '对照表值类型'], [26, 22, 32, 32, 14, 14, 22, 22, 22])
        report.start('仅在主表', ['原行号', *base.schema])
        report.start('仅在对照表', ['原行号', *other.schema])
        report.start('待核对', ['来源', '原行号', '主键值', '原因', '主表同键行数', '对照表同键行数'], [16, 14, 34, 32, 18, 18])
        report.start('字段对应', ['主表字段', '对照表字段', '用途'], [30, 30, 26])
        for column in base.schema:
            role = '主键' if column in keys else '比对' if column in fields else '未选择' if column in pairs else '未对应'
            report.append('字段对应', [column, pairs.get(column, ''), role])
        for column in ignored_other:
            report.append('字段对应', ['', column, '未对应'])

        for is_base, sheet, key_columns in [(True, base, keys), (False, other, other_keys)]:
            label = '主表' if is_base else '对照表'
            for row in sheet.records:
                checkpoint()
                key = _key(row, key_columns, options)
                issue = _key_issue(row, key, key_columns)
                left_count, right_count = base_counts[key], other_counts[key]
                if not issue and (left_count > 1 or right_count > 1):
                    issue = '两表主键均重复' if min(left_count, right_count) > 1 else '主表主键重复' if left_count > 1 else '对照表主键重复'
                if issue:
                    summary['unresolvedRows'] += 1
                    summary['unresolvedBaseRows' if is_base else 'unresolvedCompareRows'] += 1
                    line = row_number(row)
                    value = _key_label(row, key_columns)
                    report.append('待核对', [label, line, value, issue, left_count, right_count])
                    if len(result['unresolvedSample']) < 100:
                        result['unresolvedSample'].append({'side': label, 'row': line, 'key': _clip(value), 'reason': issue,
                                                           'baseCount': left_count, 'compareCount': right_count})
                    continue
                summary['baseRows' if is_base else 'compareRows'] += 1
                if not left_count or not right_count:
                    kind = 'missing' if is_base else 'added'
                    summary[kind + 'Rows'] += 1
                    line = row_number(row)
                    if destination:
                        report.append('仅在' + label, [line, *(_display(row, column) for column in sheet.schema)])
                    if len(result[kind + 'Sample']) < 30:
                        result[kind + 'Sample'].append({column: _clip(_display(row, column)) for column in sheet.schema[:100]})
                        result[kind + 'RowsSample'].append(line)
                    continue
                if not is_base:
                    continue
                other_row = right_index[key]
                modified = False
                for column in fields:
                    source_column = pairs[column]
                    left, right = row[column], other_row[source_column]
                    if (_special(row, column) == _special(other_row, source_column)
                            and _same(left, right, options, tolerance)):
                        continue
                    if not modified:
                        modified = True
                        key_label = _key_label(row, keys)
                        left_line, right_line = row_number(row), row_number(other_row)
                    summary['diffCells'] += 1
                    if not destination and len(result['diffs']) >= 100:
                        continue
                    left_text, right_text = _display(row, column), _display(other_row, source_column)
                    left_type, right_type = _type_label(row, column), _type_label(other_row, source_column)
                    report.append('差异明细', [key_label, column, left_text, right_text, left_line, right_line,
                                             source_column, left_type, right_type])
                    if len(result['diffs']) < 100:
                        result['diffs'].append({
                            'key': _clip(key_label), 'column': column, 'compareColumn': source_column,
                            'baseValue': _clip(left_text), 'compareValue': _clip(right_text),
                            'baseType': left_type, 'compareType': right_type,
                            'baseRow': left_line, 'compareRow': right_line,
                        })
                summary['modifiedRows' if modified else 'unchangedRows'] += 1

        if destination:
            for metric, value in [
                ('主表文件', f'{base.path.name} ({base.name})'), ('对照表文件', f'{other.path.name} ({other.name})'),
                ('主表与对照表的表头行', f'{base.header_row} / {other.header_row}'),
                ('主键列', key_names), ('比对列数', len(fields)), ('比对范围', '所选字段' if fields else '仅核对主键是否存在'),
                ('忽略首尾空格', '是' if options.get('trimText', True) else '否'), ('忽略大小写', '是' if options.get('ignoreCase') else '否'),
                ('非主键数值绝对容差', str(tolerance)), ('公式比对方式', '缓存值' if options.get('formulaPolicy') == 'values' else '公式文本'),
                ('主表数据行数', len(base.records)), ('对照表数据行数', len(other.records)),
                ('主表有效行数', summary['baseRows']), ('对照表有效行数', summary['compareRows']),
                ('所选字段一致行数' if fields else '仅主键匹配行数', summary['unchangedRows']),
                ('存在差异行数', summary['modifiedRows']), ('差异单元格总数', summary['diffCells']),
                ('仅在主表行数', summary['missingRows']), ('仅在对照表行数', summary['addedRows']),
                ('主表待核对行数', summary['unresolvedBaseRows']), ('对照表待核对行数', summary['unresolvedCompareRows']),
                ('说明', '待核对行单列，不计入差异、一致或单侧记录。原行号对应源工作表。'),
                ('数值显示', '整数的纯零占位格式会显示前导零。匹配与比对使用原值，不比较格式。'),
                ('值类型', '公式、Excel 错误值与同名文本分开核对。报告中的公式和错误值均写成文本。'),
                ('生成时间', datetime.now().strftime('%Y-%m-%d %H:%M:%S')),
            ]:
                report.append('核对概览', [metric, value])
            output = report.save()
            result.update(output=str(output), outputDir=str(output.parent))
    result['msg'] = (
        f'{"核对完成" if destination else "预览完成"}，{"一致" if fields else "主键匹配"} {summary["unchangedRows"]} 行，'
        f'差异 {summary["modifiedRows"]} 行，仅主表 {summary["missingRows"]} 行，仅对照表 {summary["addedRows"]} 行，'
        f'待核对 {summary["unresolvedRows"]} 行'
    )
    return result
