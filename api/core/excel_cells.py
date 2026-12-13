"""Common Excel row provenance and safe display cells for exported reports."""
import re
from decimal import Decimal, InvalidOperation
from pathlib import Path

from openpyxl.cell import WriteOnlyCell
from openpyxl.compat import safe_string
from openpyxl.formula.tokenizer import Tokenizer
from openpyxl.formula.translate import Translator
from openpyxl.styles import Font, PatternFill
from openpyxl.utils.cell import column_index_from_string, coordinate_from_string, get_column_letter

from api.core.context import checkpoint

_HEADER_FONT = Font(bold=True, color='FFFFFF')
_HEADER_FILL = PatternFill('solid', fgColor='24674F')
_ILLEGAL = re.compile(r'[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]')
_ZERO_MASK = re.compile(r'0{2,255}')


def display_value(value, metadata):
    """Render unambiguous integer codes. Keep stored values for sorting and export."""
    if type(value) not in (int, float) or (type(value) is float and not value.is_integer()):
        return value
    mask = metadata.get('format') or ''
    if not _ZERO_MASK.fullmatch(mask):
        # JSON numbers are converted to doubles by the WebView.
        return str(value) if type(value) is int and abs(value) >= 2**53 else value
    return ('-' if value < 0 else '') + str(abs(int(value))).zfill(len(mask))


def output_value(value, metadata, column, row):
    """The preview and the writer must translate a moved formula identically."""
    if metadata.get('type') != 'f' or not isinstance(value, str):
        return value
    origin = metadata['coordinate']
    formula = Translator(value, origin=origin).translate_formula(f'{get_column_letter(column)}{row}')
    if len(formula[1:].encode('utf-16-le')) > 2 * 8192:
        raise ValueError(f'{origin} 平移后的公式超出 Excel 长度限制，请使用缓存值策略')
    return formula


def validate_cell_text(value, location):
    # openpyxl truncates strings before assigning them to a cell. Reject first,
    # including composed headers and joined labels for multi-column keys.
    if not isinstance(value, str):
        return
    if (_ILLEGAL.search(value) or value.count('\n') > 253 or
            (len(value) > 16383 and len(value.encode('utf-16-le')) > 2 * 32767)):
        raise ValueError(f'{location} 含 Excel 不支持的字符、换行过多或文本过长，请缩短后再导出')


def integer_loses_precision(value):
    """Check the installed writer's conversion, rather than rejecting by digit count."""
    if type(value) is not int or abs(value) < 2**53:
        return False
    try:
        return Decimal(safe_string(value)) != value
    except (InvalidOperation, OverflowError):
        return True


def row_number(row):
    for cell in row.get('_cells', {}).values():
        if cell.get('coordinate'):
            return coordinate_from_string(cell['coordinate'])[1]
    return None


def validate_export_rows(schema, rows):
    """Reject unsupported formulas before opening any of a group of output files."""
    if len(schema) > 16384 or len(rows) >= 1048576:
        raise ValueError('数据超过 Excel 工作表限制，请先拆分或减少字段')
    for column, name in enumerate(schema, 1):
        validate_cell_text(name, f'第 {column} 列表头')
    positions = {name: index for index, name in enumerate(schema, 1)}
    for index, row in enumerate(rows):
        if index % 500 == 0:
            checkpoint()
        for name, cell in row.get('_cells', {}).items():
            if name not in positions:
                continue
            if cell.get('type') != 'f':
                value = row.get(name)
                if integer_loses_precision(value):
                    raise ValueError(f'工作表“{row.get("_source", "")}”的 {cell.get("coordinate") or name} '
                                     f'（字段“{name}”）导出为数字会改变末位，请先将原始长编号以文本形式保存')
                validate_cell_text(value, cell.get('coordinate') or '数据单元格')
                continue
            coordinate = cell['coordinate']
            column, line = coordinate_from_string(coordinate)
            if column != get_column_letter(positions[name]):
                raise ValueError(f'{coordinate} 所在列改变了位置，请改用缓存值策略')
            for token in Tokenizer(row[name]).items:
                if token.type == 'FUNC' and token.subtype == 'OPEN':
                    if token.value[:-1].strip().upper().split('.')[-1] in {'INDIRECT', 'OFFSET'}:
                        raise ValueError(f'{coordinate} 含动态引用，请先计算并改用缓存值策略')
                if token.type != 'OPERAND' or token.subtype != 'RANGE':
                    continue
                for reference in token.value.split(':'):
                    match = re.fullmatch(r'([A-Za-z]{1,3})(\d+)', reference)
                    if not match or int(match[2]) != line or column_index_from_string(match[1]) > len(schema):
                        raise ValueError(f'{coordinate} 仅支持输出范围内的本行相对引用，请先计算并改用缓存值策略')


def report_cell(sheet, value, heading=False, *, location=None):
    if integer_loses_precision(value):
        value = str(value)
    validate_cell_text(value, location or sheet.title)
    cell = WriteOnlyCell(sheet, value=value)
    # A formula-looking source string or header must be inert in the report.
    if isinstance(value, str):
        cell.data_type = 's'
    if heading:
        cell.font = _HEADER_FONT
        cell.fill = _HEADER_FILL
    return cell


def close_stream(book):
    """A cancelled or rejected write-only workbook can leave temporary XML behind."""
    for sheet in book.worksheets:
        if not sheet.closed:
            sheet.close()
        writer = getattr(sheet, '_writer', None)
        if writer and Path(writer.out).exists():
            writer.cleanup()
    book.close()
