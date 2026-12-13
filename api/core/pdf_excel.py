"""Export ruled or scanned PDF tables to text-safe XLSX sheets with a source index."""
from __future__ import annotations

import unicodedata
from dataclasses import dataclass
from pathlib import Path

import fitz
from openpyxl import Workbook
from openpyxl.styles import Alignment
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.hyperlink import Hyperlink

from api.core.context import TaskCancelled, checkpoint, iter_progress, report_progress
from api.core.excel_cells import close_stream, report_cell
from api.core.ocr_runtime import OcrUnavailable
from api.core.ocr_table import TableDataError, mark_review_cells, review_columns
from api.core.outputs import generated_name, write_output
from api.core.pdf_excel_ocr import local_recognizer, read_scan
from api.core.pdf_pages import parse_page_spec
from api.core.pdf_render import check_source, open_document

_MAX_PAGES = 2000
_MAX_TABLES = 2000
_MAX_SHEETS = 200  # Each distinct stack can hold an open worksheet stream.
_MAX_CELLS = 1_000_000
_MAX_PAGE_CELLS = 12_000
_MAX_PAGE_CHARS = 60_000
_MAX_COLUMNS = 512
_WRAP = Alignment(vertical='top', wrap_text=True)


def _tables(page):
    # find_tables builds a character dictionary and compares vector paths in
    # memory. Skip scans and bound dense pages before entering that operation.
    text = page.get_text('text')
    if not text.strip():
        return []
    drawing_items = sum(len(path['items']) for path in page.get_cdrawings())
    if not drawing_items:
        return []
    if len(text) > _MAX_PAGE_CHARS or drawing_items > 6000:
        raise ValueError('页面文字或图形过于密集，请调整页码或改用“表格 OCR”')
    checkpoint()
    previous = bool(fitz.TOOLS.set_small_glyph_heights())
    try:
        return page.find_tables(strategy='lines_strict').tables
    finally:
        # PyMuPDF 1.24 changes this process-wide flag even when detection fails.
        fitz.TOOLS.set_small_glyph_heights(previous)


def _header_key(values):
    """A PDF grid may start with data. Never deduplicate an ambiguous heading."""
    labels = [(value or '').strip() for value in values]
    if len(labels) < 2 or len(set(labels)) != len(labels):
        return None
    for label in labels:
        if (not label or len(label) > 128 or '\ufffd' in label or label.startswith(('=', '+', '-', '@'))
                or not any(char.isalpha() for char in label)):
            return None
    # Use the actual text, including whitespace, case and column order.
    return tuple(values)


def _read_grid(table):
    rows = table.extract()
    if not rows or not any((value or '').strip() for row in rows for value in row):
        return None
    if not rows[0] or any(len(row) != len(rows[0]) for row in rows):
        raise ValueError('表格列数不一致，请核对原页')
    notes = []
    header = table.header
    external = header.names if header and header.external else None
    has_external = (external is not None and len(external) == len(rows[0])
                    and all((name or '').strip() for name in external))
    if has_external:
        # Retain a full external row even when numeric or duplicate labels
        # make it unsafe to use as a grouping key.
        rows.insert(0, list(external))
    elif external is not None:
        notes.append('表外文字未作为表头')
    key = _header_key(rows[0]) if any((value or '').strip() for row in rows[1:] for value in row) else None
    origin = '表格上方' if has_external else ('表格首行' if key else '未确认')
    if not key and has_external:
        notes.append('表外文字已保留，请核对是否为表头')
    if any(None in row for row in rows):
        notes.append('合并或缺失的格位留空')
    if any('\ufffd' in (value or '') for row in rows for value in row):
        notes.append('包含无法解码的文字')
    return rows, key, origin, notes


def _text_cell(sheet, value, heading, row, column):
    # report_cell forces an explicit string type even for "=..." and "#N/A".
    location = f'{sheet.title} 的 {get_column_letter(column)}{row}'
    try:
        cell = report_cell(sheet, value, heading, location=location)
    except ValueError:
        raise TableDataError(f'{location} 含 Excel 不支持的字符、换行过多或文本过长，请核对原页') from None
    cell.number_format = '@'
    cell.alignment = _WRAP
    return cell


@dataclass
class _DataSheet:
    sheet: object
    count: int = 0
    blocks: bool = False

    def fit_columns(self, grids):
        # Write-only sheets require dimensions before their first row. Include
        # later blocks even when they have more columns than the first table.
        widths = {}
        for rows in grids:
            checkpoint()
            for index, values in enumerate(zip(*rows[:40], strict=False), 1):
                width = max(sum(2 if unicodedata.east_asian_width(char) in 'WF' else 1
                                for char in (value or '')[:48]) for value in values)
                widths[index] = min(50, max(widths.get(index, 12), width + 2))
        for index, width in widths.items():
            self.sheet.column_dimensions[get_column_letter(index)].width = width

    def append(self, rows, heading, pending=()):
        if self.blocks and self.count:
            self.sheet.append([])
            self.count += 1
        if not self.blocks and not self.count:
            if heading:
                self.sheet.freeze_panes = 'A2'
            self.fit_columns((rows,))
        start = self.count + 1
        positions = review_columns(pending)
        for line, row in enumerate(rows, 1):
            checkpoint()
            self.count += 1
            header = heading and line == 1 and (self.blocks or start == 1)
            cells = [_text_cell(self.sheet, value, header, self.count, column)
                     for column, value in enumerate(row, 1)]
            mark_review_cells(cells, positions.get(line, ()), header)
            self.sheet.append(cells)
        if heading and not self.blocks:
            self.sheet.auto_filter.ref = f'A1:{get_column_letter(len(rows[0]))}{self.count}'
        return start


def _write_index(book, records, *, ocr=False):
    sheet = book.create_sheet('提取记录')
    headings = ('原页码', '页内表号', '工作表', '起始行', '结束行', '写入行数', '列数', '表头位置', '处理方式', '核对提示')
    widths = (11, 12, 25, 11, 11, 12, 10, 16, 20, 54)
    if ocr:
        headings += ('待核对格数', '未定位片段数', '逆时针校正（度）')
        widths += (14, 16, 21)
    for index, width in enumerate(widths, 1):
        sheet.column_dimensions[get_column_letter(index)].width = width
    sheet.freeze_panes = 'A2'
    sheet.auto_filter.ref = f'A1:{get_column_letter(len(headings))}{len(records) + 1}'
    sheet.append([report_cell(sheet, label, True) for label in headings])
    for record in records:
        checkpoint()
        cells = [report_cell(sheet, value) for value in record]
        if record[2]:
            # Only internally generated sheet names and row numbers become links.
            cells[2].hyperlink = Hyperlink(ref='', location=f"'{record[2]}'!A{record[3]}")
            cells[2].style = 'Hyperlink'
        cells[9].alignment = _WRAP
        sheet.append(cells)
    sheet.close()


def _page_summary(numbers, issue):
    pages = '、'.join(map(str, numbers[:12]))
    if len(numbers) > 12:
        pages += '…'
    return f'{len(numbers)} 页{issue}（原页码 {pages}）'


class _TableExport:
    def __init__(self, book, mode):
        self.book = book
        self.mode = mode
        self.groups = {}
        self.records = []
        self.table_pages = []
        self.empty_pages = []
        self.tables = self.sheets = self.rows = self.cells = 0
        self.unconfirmed = self.review = self.skipped = 0
        self.ocr_pages = []
        self.ocr_failed_pages = []
        self.ocr_empty_pages = []
        self.low_confidence_pages = []
        self.marked_cells = self.unplaced = 0

    def _new_sheet(self, title):
        if self.sheets >= _MAX_SHEETS:
            hint = '请分批选页' if self.mode == 'ocr' else '请分批选页或合并同表头表格'
            raise TableDataError(f'数据工作表超过 200 张，{hint}')
        self.sheets += 1
        return _DataSheet(self.book.create_sheet(title))

    def _count_grid(self, rows):
        self.tables += 1
        self.cells += len(rows) * len(rows[0])
        if self.cells > _MAX_CELLS:
            raise TableDataError('单元格总数超过 100 万，请分批选页')

    def add_page(self, page, number):
        page_cells = 0
        extracted = []
        # This PyMuPDF release uses a shared character cache. Extract all
        # grids before loading the next page, inside open_document's lock.
        for ordinal, table in enumerate(_tables(page), 1):
            checkpoint()
            if self.tables + self.skipped + ordinal > _MAX_TABLES:
                raise ValueError('检测到的表格超过 2,000 张，请分批选页')
            columns = table.col_count
            page_cells += table.row_count * columns
            if page_cells > _MAX_PAGE_CELLS or columns > _MAX_COLUMNS:
                raise ValueError('单页表格超过 12,000 个格位或单表超过 512 列，请调整页码或改用“表格 OCR”')
            grid = _read_grid(table)
            extracted.append((ordinal, columns, grid))

        grids = [grid[0] for _, _, grid in extracted if grid]
        page_sheet = None
        if grids and self.mode == 'pages':
            page_sheet = self._new_sheet(f'第{number}页')
            if len(grids) > 1:
                page_sheet.blocks = True
                page_sheet.fit_columns(grids)
        for ordinal, columns, grid in extracted:
            checkpoint()
            if grid:
                self._append(number, ordinal, *grid, page_sheet=page_sheet)
            else:
                self.skipped += 1
                self.records.append((number, ordinal, None, None, None, 0, columns, None, '空表', '格内没有可提取的文字'))
        if page_sheet:
            page_sheet.sheet.close()
        if not grids:
            self.empty_pages.append(number)
            if not extracted:
                self.records.append((number, None, None, None, None, 0, None, None, '未找到表格', '未提取到带边框的文字表格'))
        else:
            self.table_pages.append(number)

    def _append(self, number, ordinal, rows, key, origin, notes, *, page_sheet):
        self._count_grid(rows)
        columns = len(rows[0])
        if notes:
            self.review += 1
        group = key if self.mode == 'stack' else None
        if page_sheet:
            target = page_sheet
            action = '同页分块，间隔一行' if target.count else '按页新建工作表'
        elif group in self.groups:
            target = self.groups[group]
            rows = rows[1:]
            action = '合并，略去重复表头'
        else:
            target = self._new_sheet(f'第{number}页_表{ordinal}')
            action = '新建工作表'
            if group:
                self.groups[group] = target
            elif self.mode == 'stack':
                self.unconfirmed += 1
                notes.append('表头不明确，单独保留全部行')
        start = target.append(rows, bool(key))
        self.rows += len(rows)
        self.records.append((number, ordinal, target.sheet.title, start, target.count, len(rows), columns,
                             origin, action, '；'.join(notes)))
        if not group and not page_sheet:
            target.sheet.close()

    def add_scan(self, doc, number, recognize):
        scan = read_scan(doc, number, recognize, max_chars=_MAX_PAGE_CHARS,
                         max_cells=_MAX_PAGE_CELLS, max_columns=_MAX_COLUMNS)
        if scan.failure:
            self.ocr_failed_pages.append(number)
            self.records.append((number, None, None, None, None, 0, None, None,
                                 'OCR 失败', scan.failure, None, None, None))
            return

        self.ocr_pages.append(number)
        self.unplaced += scan.unplaced
        if not scan.rows:
            self.empty_pages.append(number)
            if scan.has_text:
                action = '未找到规则表格'
                note = '已识别到文字，未找到两行至少两列对齐的内容，可用“表格 OCR”手工校对'
            else:
                self.ocr_empty_pages.append(number)
                action = '未识别到文字'
                note = '请检查原页是否空白或图像不清晰'
            self.records.append((number, None, None, None, None, 0, None, None, action, note,
                                 0, scan.unplaced, scan.rotation))
            return

        self._count_grid(scan.rows)
        target = self._new_sheet(f'第{number}页')
        start = target.append(scan.rows, False, scan.pending)
        target.sheet.close()
        self.table_pages.append(number)
        self.rows += target.count
        notes = ['整页按文字位置推断行列，请核对错列及页眉页脚']
        if scan.pending:
            self.low_confidence_pages.append(number)
            self.marked_cells += len(scan.pending)
            notes.append('低于 80% 的格子已标黄')
        if scan.unplaced:
            notes.append('未定位的文字未写入')
        self.records.append((number, 1, target.sheet.title, start, target.count, target.count, len(scan.rows[0]),
                             '未指定', '扫描表格 OCR', '；'.join(notes), len(scan.pending), scan.unplaced, scan.rotation))

    def _scan_issues(self):
        empty = set(self.ocr_empty_pages)
        nongrid = [number for number in self.empty_pages if number not in empty]
        issues = []
        if self.ocr_failed_pages:
            issues.append(_page_summary(self.ocr_failed_pages, '无法读取图像或完成 OCR'))
        if self.ocr_empty_pages:
            issues.append(_page_summary(self.ocr_empty_pages, '未识别到文字'))
        if nongrid:
            issues.append(_page_summary(nongrid, '已识别文字但未找到规则表格'))
        if self.unplaced:
            issues.append(f'{self.unplaced} 个文字片段无法定位，未写入表格')
        return issues

    def finish(self):
        ocr = self.mode == 'ocr'
        issues = self._scan_issues() if ocr else []
        if not self.tables:
            if ocr:
                reasons = '。'.join(issues)
                raise ValueError(f'未提取到可用的扫描表格。{reasons}。未生成工作簿，请核对原页或使用“表格 OCR”校对')
            raise ValueError('所选页未找到带边框的文字表格。扫描件可选择扫描表格模式或使用“表格 OCR”校对')
        for target in self.groups.values():
            checkpoint()
            target.sheet.close()
        _write_index(self.book, self.records, ocr=ocr)
        warnings = [f'{issue}，详见“提取记录”' for issue in issues]
        if self.low_confidence_pages:
            summary = _page_summary(self.low_confidence_pages, '含置信度低于 80% 的文字')
            warnings.append(f'{summary}，已标黄 {self.marked_cells} 个单元格，请对照原页核对')
        if not ocr and self.empty_pages:
            warnings.append(_page_summary(self.empty_pages, '未找到带边框的文字表格') + '，详见“提取记录”')
        if self.skipped:
            warnings.append(f'{self.skipped} 张表格内没有可提取的文字，已在“提取记录”标明')
        if self.unconfirmed:
            warnings.append(f'{self.unconfirmed} 张表的表头不明确，已单独保留全部行')
        if self.review:
            warnings.append(f'{self.review} 张表含不规则格位、疑似表外文字或无法解码的文字，请按“提取记录”核对')
        return {
            'pdfExcelMode': self.mode, 'tableCount': self.tables, 'sheetCount': self.sheets,
            'rowCount': self.rows, 'stackedTableCount': self.tables - self.sheets if self.mode == 'stack' else 0,
            'pageBlockCount': self.tables - self.sheets if self.mode == 'pages' else 0,
            'tablePages': self.table_pages, 'noTablePages': self.empty_pages, 'warnings': warnings,
            'ocrPages': self.ocr_pages, 'ocrFailedPages': self.ocr_failed_pages,
            'ocrEmptyPages': self.ocr_empty_pages, 'lowConfidencePages': self.low_confidence_pages,
            'markedCells': self.marked_cells, 'unplaced': self.unplaced,
        }


def export_pdf_excel(source, output_dir, mode, spec, signature, password=None):
    if mode not in ('tables', 'stack', 'pages', 'ocr'):
        raise ValueError('请选择按表、按页、合并同表头或扫描表格 OCR 模式')
    checkpoint()
    source = Path(source)
    expected = check_source(source, signature)
    book = Workbook(write_only=True)
    try:
        export = _TableExport(book, mode)
        with open_document(source, password, require_copy=True) as doc:
            total = doc.page_count
            pages = parse_page_spec(spec, total) if str(spec or '').strip() else range(1, total + 1)
            if len(pages) > _MAX_PAGES:
                raise ValueError('每次最多提取 2,000 页，请分批选页')
            recognize = local_recognizer() if mode == 'ocr' else None
            label = '正在识别 PDF 扫描表格' if recognize else '正在提取 PDF 表格'
            for number in iter_progress(pages, label):
                if recognize:
                    check_source(source, expected)
                try:
                    if recognize:
                        export.add_scan(doc, number, recognize)
                    else:
                        export.add_page(doc.load_page(number - 1), number)
                except (TaskCancelled, MemoryError, OcrUnavailable):
                    raise
                except Exception as exc:
                    if recognize and not isinstance(exc, TableDataError):
                        raise ValueError(f'第 {number} 页扫描表格写入失败，请检查原页和可用磁盘空间') from None
                    raise ValueError(f'第 {number} 页表格提取失败：{exc}') from exc
        check_source(source, expected)
        report_progress(len(pages), len(pages), '正在写入 Excel 工作簿')
        metadata = export.finish()

        def save(path):
            checkpoint()
            with path.open('wb') as handle:
                book.save(handle)
            check_source(source, expected)

        path = write_output(Path(output_dir) / generated_name(source.stem, '', '.xlsx'), save)
    finally:
        close_stream(book)
    return {'outputs': [{
        'path': str(path), 'fileName': path.name, 'engine': 'PPX',
        'sourcePages': total, 'selectedPages': len(pages), **metadata,
    }]}
