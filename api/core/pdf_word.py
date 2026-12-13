"""Convert conservative PDF layouts to Word, retaining unsupported pages as pictures."""
from __future__ import annotations

import hashlib
import math
import re
from bisect import bisect_right
from dataclasses import dataclass, field
from itertools import groupby
from statistics import median

import fitz
from docx.enum.section import WD_ORIENT, WD_SECTION
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_COLOR_INDEX
from docx.opc.constants import CONTENT_TYPE as CT
from docx.opc.constants import RELATIONSHIP_TYPE as RT
from docx.opc.packuri import PackURI
from docx.opc.part import Part
from docx.oxml.shape import CT_Inline
from docx.shared import Pt, RGBColor
from docx.text.paragraph import Paragraph

from api.core.context import TaskCancelled, checkpoint
from api.core.ocr_runtime import OcrUnavailable
from api.core.pdf_render import raster_pixmap


def word_text(value):
    # PDF strings can contain characters forbidden in Word XML.
    return re.sub(r'[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]', '', value)


def add_spans(paragraph, spans):
    found = False
    for span in spans:
        text = word_text(span.get('text', ''))
        found |= bool(text.strip())
        run = paragraph.add_run(text)
        style = span.get('flags', 0)
        run.bold = bool(style & fitz.TEXT_FONT_BOLD)
        run.italic = bool(style & fitz.TEXT_FONT_ITALIC)
        run.font.size = Pt(max(1, min(span.get('size', 11), 200)))
        color = span.get('color', 0)
        if 0 <= color <= 0xFFFFFF:
            run.font.color.rgb = RGBColor.from_string(f'{color:06X}')
        if span.get('lowConfidence'):
            run.font.highlight_color = WD_COLOR_INDEX.YELLOW
    return found


class _ImagePart(Part):
    """Keep compressed pixels in one temporary file until the DOCX writer requests them."""

    def __init__(self, package, stream, index, data):
        self.name = f'ppx{index}.jpg'
        super().__init__(PackURI('/word/media/' + self.name), CT.JPEG, package=package)
        self._stream = stream
        self._offset = stream.seek(0, 2)
        self._length = len(data)
        if stream.write(data) != self._length:
            raise OSError('图片缓存写入不完整')

    @property
    def blob(self):
        checkpoint()
        self._stream.seek(self._offset)
        data = self._stream.read(self._length)
        if len(data) != self._length:
            raise OSError('图片缓存读取不完整')
        return data


class _UsePageImage(Exception):
    """Known layout that cannot be represented faithfully by a flowing Word page."""


@dataclass
class _Paragraph:
    rect: fitz.Rect
    lines: list = field(default_factory=list)


@dataclass
class _Picture:
    rect: fitz.Rect
    part: _ImagePart | None = None


@dataclass(eq=False)
class _Cell:
    """One text/image destination, even when it occupies several grid positions."""

    rect: fitz.Rect
    start: tuple[int, int]
    stop: tuple[int, int]  # Exclusive row and column indices.
    items: list = field(default_factory=list)

    @property
    def merged(self):
        return self.stop != (self.start[0] + 1, self.start[1] + 1)


class _Grid:
    """Accept only a complete, non-overlapping tiling of rectangular cells."""

    def __init__(self, table):
        # Table.rows inserts None wherever no rectangle starts. Such a slot can
        # be a continuation OR a hole. Never infer a span from None or text.
        boxes = table.cells
        if not boxes or len(boxes) > 2500:
            raise _UsePageImage('表格单元格过多或结构不完整')
        if any(box is None or not all(map(math.isfinite, box)) or box[0] >= box[2] or box[1] >= box[3]
               for box in boxes):
            raise _UsePageImage('表格单元格边界无效')
        bbox = table.bbox
        self.rect = fitz.Rect(bbox)
        # In a complete tiling every interior right / bottom edge must also
        # be a left / top edge. Compare the original coordinates before fitz
        # rounds them to single precision.
        self.x = sorted({box[0] for box in boxes}) + [bbox[2]]
        self.y = sorted({box[1] for box in boxes}) + [bbox[3]]
        rows, columns = len(self.y) - 1, len(self.x) - 1
        self.slot_count = rows * columns
        if not 1 <= columns <= 63 or self.slot_count > 2500:
            raise _UsePageImage('表格行列过多或结构不完整')
        spanning = len(boxes) != self.slot_count
        if spanning and any(b - a <= 0.5 for axis in (self.x, self.y) for a, b in zip(axis, axis[1:], strict=False)):
            raise _UsePageImage('合并单元格边界过近')
        xs = {x: i for i, x in enumerate(self.x)}
        ys = {y: i for i, y in enumerate(self.y)}
        self.cells, self._owners = [], {}
        for left, top, right, bottom in sorted(boxes, key=lambda box: (box[1], box[0])):
            i, j = ys[top], xs[left]
            if spanning:
                if right not in xs or bottom not in ys:
                    raise _UsePageImage('合并单元格边界不齐')
                end_i, end_j = ys[bottom], xs[right]
                # python-docx 1.1.2 grows vertical spans by recursion.
                if end_i - i > 64:
                    raise _UsePageImage('合并单元格跨越行数过多')
            else:
                end_i, end_j = i + 1, j + 1
                if abs(right - self.x[end_j]) > 0.5 or abs(bottom - self.y[end_i]) > 0.5:
                    raise _UsePageImage('表格网格不规则')
            rect = fitz.Rect(left, top, self.x[end_j], self.y[end_i])
            if rect.is_empty:
                raise _UsePageImage('表格网格不规则')
            cell = _Cell(rect, (i, j), (end_i, end_j))
            for row in range(i, end_i):
                for column in range(j, end_j):
                    if (row, column) in self._owners:
                        raise _UsePageImage('表格单元格重叠')
                    self._owners[row, column] = cell
            self.cells.append(cell)
        if len(self._owners) != self.slot_count:
            raise _UsePageImage('表格单元格缺失边界')
        self.merge_count = sum(cell.merged for cell in self.cells)

    def target(self, rect, *, letter=False):
        x, y = (rect[0] + rect[2]) / 2, (rect[1] + rect[3]) / 2
        if self.x[0] <= x < self.x[-1] and self.y[0] <= y < self.y[-1]:
            cell = self._owners[bisect_right(self.y, y) - 1, bisect_right(self.x, x) - 1]
            if letter and self.merge_count:
                # A letter may cross an internal grid position in the same
                # merged cell, but must not straddle two actual cells.
                box = cell.rect
                if max(box.x0 - rect[0], box.y0 - rect[1], rect[2] - box.x1, rect[3] - box.y1) > 0.5:
                    raise _UsePageImage('文字跨越合并表格的单元格边界')
            return cell
        if (letter and self.merge_count
                and min(rect[2], self.x[-1]) - max(rect[0], self.x[0]) > 0.5
                and min(rect[3], self.y[-1]) - max(rect[1], self.y[0]) > 0.5):
            raise _UsePageImage('文字跨越合并表格的外边界')
        return None


def _tables(page):
    grids = []
    cells = 0
    for table in page.find_tables(strategy='lines_strict').tables:
        checkpoint()
        grid = _Grid(table)
        cells += grid.slot_count
        if cells > 2500 or len(grids) >= 48:
            raise _UsePageImage('单页包含过多表格或单元格')
        if not page.rect.contains(grid.rect) or any(grid.rect.intersects(old.rect) for old in grids):
            raise _UsePageImage('表格重叠或超出页面')
        grids.append(grid)
    return grids


def _searchable_scan(page, image, text_boxes):
    """A scan with a searchable overlay, without visible text, stamps or other art."""
    if min(image['width'], image['height']) < 128:
        return False
    paper = page.rect
    cover = fitz.Rect(image['bbox']) & paper
    if cover.is_empty or cover.get_area() < 0.90 * paper.get_area():
        return False
    if page.annot_xrefs():
        return False
    # A page number or running header alone is not evidence that the scan's
    # body text has been recognized. Repeated OCR passes may also disagree.
    body_line = False
    active = []
    for position, box in enumerate(sorted(text_boxes, key=lambda item: item.y0)):
        if position % 128 == 0:
            checkpoint()
        if box.is_empty or not cover.contains(box):
            return False
        center = (box.y0 + box.y1) / 2
        if paper.y0 + paper.height * 0.1 <= center <= paper.y1 - paper.height * 0.1:
            body_line = True
        active = [prior for prior in active if prior.y1 > box.y0]
        if len(active) >= 128:  # Bound the work on dense or malformed layers.
            return False
        for prior in active:
            overlap_x = min(box.x1, prior.x1) - max(box.x0, prior.x0)
            overlap_y = min(box.y1, prior.y1) - box.y0
            if overlap_x > min(box.width, prior.width) / 2 and overlap_y > min(box.height, prior.height) / 2:
                return False
        active.append(box)
    if not body_line:
        return False
    checkpoint()
    image_count = 0
    hidden = False
    for kind, _ in page.get_bboxlog():
        if kind == 'fill-image':
            image_count += 1
        elif kind == 'ignore-text':
            hidden = True
        else:
            return False
    return image_count == 1 and hidden


def _layout(page, *, prefer_scan_text=False):
    # find_tables() temporarily sets a process-global flag. Keep the same glyph
    # bounds for the cell assignment and restore the setting even on failure.
    previous = bool(fitz.TOOLS.set_small_glyph_heights())
    try:
        fitz.TOOLS.set_small_glyph_heights(True)
        grids = _tables(page)
        flags = fitz.TEXTFLAGS_RAWDICT & ~fitz.TEXT_PRESERVE_IMAGES
        blocks = page.get_text('rawdict', flags=flags, sort=True)['blocks']
    finally:
        fitz.TOOLS.set_small_glyph_heights(previous)

    body = list(grids)
    text_boxes = []
    # Check the outer edges of merged tables before a touching, regular table
    # can claim a letter whose center falls on its side of the border.
    glyph_grids = sorted(grids, key=lambda grid: not grid.merge_count)

    def destination(char):
        letter = bool(char['c'].strip())
        for grid in glyph_grids:
            cell = grid.target(char['bbox'], letter=letter)
            if cell is not None:
                return cell
        return None

    for block in blocks:
        checkpoint()
        paragraphs = {}
        for line in block.get('lines', []):
            if line.get('wmode') or line.get('dir', (1, 0))[0] < 0.999:
                raise _UsePageImage('含竖排或倾斜文字')
            fragments, boxes = {}, {}
            for span in line['spans']:
                for key, chars in groupby(span['chars'], destination):
                    letters = []
                    for char in chars:
                        letters.append(char['c'])
                        if char['c'].strip():
                            if key in boxes:
                                boxes[key].include_rect(char['bbox'])
                            else:
                                boxes[key] = fitz.Rect(char['bbox'])
                    value = word_text(''.join(letters))
                    if value:
                        fragments.setdefault(key, []).append({
                            'text': value, 'color': span['color'], 'size': span['size'], 'flags': span['flags'],
                        })
            for key, spans in fragments.items():
                if key not in boxes or not any(span['text'].strip() for span in spans):
                    continue
                text_boxes.append(boxes[key])
                if key not in paragraphs:
                    target = body if key is None else key.items
                    paragraphs[key] = _Paragraph(boxes[key])
                    target.append(paragraphs[key])
                paragraphs[key].lines.append(spans)
    if not text_boxes:
        raise _UsePageImage('无法提取有效文字')

    images = page.get_image_info()
    if prefer_scan_text and not grids and len(images) == 1 and _searchable_scan(page, images[0], text_boxes):
        # OCR can use tiny or white glyphs for text positioning. Make the
        # original (possibly corrected) text readable without inserting a
        # second copy of the same content as a page-sized image.
        for paragraph in body:
            for line in paragraph.lines:
                for span in line:
                    span['color'] = 0
                    span['size'] = min(24, max(8, span['size']))
        return body, (), True

    pictures = {}
    for info in images:
        checkpoint()
        box = fitz.Rect(info['bbox']) & page.rect
        if box.is_empty or tuple(box) in pictures:
            continue
        # A crop contains all visible layers. Never add that crop alongside
        # an overlapping paragraph or another picture with shared pixels.
        if (len(pictures) >= 128 or any(box.intersects(other.rect) for other in pictures.values())
                or any(box.intersects(other) for other in text_boxes)):
            raise _UsePageImage('图文重叠或图片布局复杂')
        target = body
        for grid in grids:
            if not grid.rect.intersects(box):
                continue
            cell = grid.target(box)
            if cell is None or not cell.rect.contains(box):
                raise _UsePageImage('图片跨越表格边界')
            target = cell.items
            break
        picture = _Picture(box)
        pictures[tuple(box)] = picture
        target.append(picture)
    return body, pictures.values(), False


def _numbers(numbers):
    groups = []
    for _, values in groupby(enumerate(sorted(numbers)), lambda pair: pair[1] - pair[0]):
        run = [value for _, value in values]
        groups.append(str(run[0]) if len(run) == 1 else f'{run[0]}–{run[-1]}')
    return '、'.join(groups)


def _ocr_rows(item, rect):
    """Group fragments from one visual baseline, retaining every recognized line."""
    from api.core.ocr_review import normalized_box

    fragments = []
    total = 0
    for line in item['lines']:
        checkpoint()
        text = word_text(str(line.get('text') or '')).strip()
        if not text:
            continue
        total += len(text)
        if total > 60_000:
            raise _UsePageImage('OCR 文字过密')
        span = {'text': text, 'lowConfidence': bool(line.get('lowConfidence'))}
        box = normalized_box(line.get('box'))
        bounds = None
        if box:
            xs, ys = zip(*box, strict=False)
            bounds = fitz.Rect(min(xs), min(ys), max(xs), max(ys))
            if bounds.is_empty or bounds.is_infinite:
                bounds = None
            else:
                size = bounds.height * rect.height / item['height'] * 0.8
                span['size'] = min(24, max(8, size))
        fragments.append((bounds, span))
    # Some older OCR outputs have no coordinates. Never drop their text or
    # invent positions relative to the other fragments on the page.
    if not fragments or any(box is None for box, _ in fragments):
        return [[span] for _, span in fragments]

    tolerance = max(3, median(box.height for box, _ in fragments) * 0.55)
    rows = []
    baseline = 0.0
    for box, span in sorted(fragments, key=lambda pair: pair[0].y0 + pair[0].y1):
        center = (box.y0 + box.y1) / 2
        if not rows or center - baseline > tolerance:
            rows.append([])
            baseline = center
        rows[-1].append((box.x0, span))
        baseline += (center - baseline) / len(rows[-1])
    paragraphs = []
    for row in rows:
        checkpoint()
        spans = []
        for _, span in sorted(row, key=lambda pair: pair[0]):
            if spans:
                spans.append({'text': '\t'})
            spans.append(span)
        paragraphs.append(spans)
    return paragraphs


class WordComposer:
    def __init__(self, document, stream, mode, *, ocr_force=False):
        self.document, self.stream, self.mode = document, stream, mode
        self.ocr_force = mode == 'ocr' and ocr_force is True
        self.image_pages = []
        self._merged_pages = []
        self._merged_count = 0
        self.reused_pages = []
        self.ocr_pages = []
        self.low_confidence_pages = []
        self.ocr_empty_pages = []
        self.ocr_failed_pages = []
        self._ocr_unavailable = ''
        self.image_count = self.table_count = self._pages = 0
        self._reasons = {}
        self._parts = {}
        normal = document.styles['Normal'].paragraph_format
        normal.space_before = normal.space_after = Pt(0)
        normal.line_spacing = 1.0
        normal.widow_control = False

    def warnings(self):
        if self.mode == 'pageImages':
            return ['所有选中页面均以整页图片保存，文字和表格不可直接编辑。']
        warnings = [f'第 {_numbers(numbers)} 页{reason}，已保留整页图片，文字不可编辑。'
                    for reason, numbers in self._reasons.items()]
        if self._merged_pages:
            warnings.append(f'原文第 {_numbers(self._merged_pages)} 页共还原 {self._merged_count} 个合并单元格，'
                            '请对照原件核对边框、文字和图片位置。')
        if self.reused_pages:
            warnings.append(f'原文第 {_numbers(self.reused_pages)} 页复用了扫描件已有的可搜索文字层，'
                            '未重新识别，也未插入扫描底图。请对照原件核对文字，签章、插图等请查看原页。')
        if self.low_confidence_pages:
            pages = _numbers(self.low_confidence_pages)
            warnings.append(f'第 {pages} 页含 OCR 置信度低于 80% 的文字，已在 Word 中用黄色标记，请对照原件核对。')
        return warnings

    def _recognize_scan(self, page, number):
        """Only the recognition phase can fall back. DOCX writes must still fail atomically."""
        if self._ocr_unavailable:
            self.ocr_failed_pages.append(number)
            return None, self._ocr_unavailable
        try:
            from api.core.ocr_pdf import recognize_page
            from api.ocr import OcrMixin

            checkpoint()
            rect = page.rect
            if min(rect.width, rect.height) <= 0 or not math.isfinite(rect.get_area()):
                raise _UsePageImage('页面尺寸无效')
            # Bound both the RGB raster and its temporary orientation copies.
            dpi = min(220, 72 * 4096 / max(rect.width, rect.height), 72 * math.sqrt(8_000_000 / rect.get_area()))
            item = recognize_page(page, dpi, {'autoRotate': True, 'confidenceThreshold': 0.8},
                                  OcrMixin._recognize_oriented)
            checkpoint()
            if item['rotation'] in (90, 270):
                rect = fitz.Rect(0, 0, rect.height, rect.width)
            rows = _ocr_rows(item, rect)
            if not rows:
                self.ocr_empty_pages.append(number)
                return None, '未识别出有效文字'
            self.ocr_pages.append(number)
            if any(span.get('lowConfidence') for row in rows for span in row):
                self.low_confidence_pages.append(number)
            return (rect, rows), ''
        except (TaskCancelled, MemoryError):
            raise
        except OcrUnavailable as exc:
            reason = self._ocr_unavailable = str(exc)
        except _UsePageImage as exc:
            reason = str(exc)
        except Exception:
            reason = '本地 OCR 识别失败'
        self.ocr_failed_pages.append(number)
        return None, reason

    def _render(self, page, picture, *, full=False):
        checkpoint()
        box = picture.rect
        if min(box.width, box.height) <= 0 or not math.isfinite(box.get_area()):
            raise ValueError('页面或图片尺寸无效')
        scale = min(2, 4096 / max(box.width, box.height), math.sqrt(4_000_000 / box.get_area()))
        if full:
            pixmap = raster_pixmap(page, 72 * scale)
        else:
            pixmap = page.get_pixmap(matrix=fitz.Matrix(scale, scale), clip=box, colorspace=fitz.csRGB, alpha=False)
        try:
            data = pixmap.tobytes('jpeg', jpg_quality=92)
        finally:
            del pixmap
        checkpoint()
        digest = hashlib.sha256(data).digest()
        if digest not in self._parts:
            self._parts[digest] = _ImagePart(self.document.part.package, self.stream, len(self._parts) + 1, data)
        picture.part = self._parts[digest]

    def _section(self, rect, full):
        if self._pages:
            section = self.document.add_section(WD_SECTION.NEW_PAGE)
            # add_section inserts an empty paragraph to terminate the old
            # section. Keep that paragraph on the same page as the picture.
            previous = Paragraph(section._sectPr.getprevious(), self.document)
            previous.paragraph_format.line_spacing = Pt(1)
        else:
            section = self.document.sections[0]
        self._pages += 1
        scale = min(1, 1584 / max(rect.width, rect.height))
        width, height = max(72, rect.width * scale), max(72, rect.height * scale)
        margin = min(8 if full else 24, width / 10, height / 10)
        section.orientation = WD_ORIENT.LANDSCAPE if rect.width > rect.height else WD_ORIENT.PORTRAIT
        section.page_width, section.page_height = Pt(width), Pt(height)
        section.header_distance = section.footer_distance = Pt(0)
        section.left_margin = section.right_margin = section.top_margin = section.bottom_margin = Pt(margin)
        return width - 2 * margin - 1, height - 2 * margin - 10

    def _picture(self, paragraph, picture, width, height, full):
        rect, part = picture.rect, picture.part
        scale = min(width / rect.width, height / rect.height)
        if not full:
            scale = min(1, scale)
        cx, cy = Pt(rect.width * scale), Pt(rect.height * scale)
        paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
        paragraph.paragraph_format.line_spacing = Pt(cy.pt + 3)
        rid = self.document.part.relate_to(part, RT.IMAGE)
        self.image_count += 1
        inline = CT_Inline.new_pic_inline(self.image_count, rid, part.name, cx, cy)
        run = paragraph.add_run()
        run.font.size = Pt(1)
        run._r.add_drawing(inline)

    def _table(self, grid, width, height):
        rows, columns = len(grid.y) - 1, len(grid.x) - 1
        table = self.document.add_table(rows=rows, cols=columns)
        table.style = 'Table Grid'
        table.alignment = WD_TABLE_ALIGNMENT.CENTER
        table.autofit = False
        widths = [width * (b - a) / grid.rect.width for a, b in zip(grid.x, grid.x[1:], strict=False)]
        for column, size in zip(table.columns, widths, strict=False):
            column.width = Pt(size)
        # Keep the original cell references. After merge(), row.cells repeats
        # the same object at every covered position and would duplicate content.
        layout = []
        for row in table.rows:
            checkpoint()
            cells = row.cells
            for cell, size in zip(cells, widths, strict=False):
                cell.width = Pt(size)
            layout.append(cells)
        for region in grid.cells:
            checkpoint()
            i, j = region.start
            end_i, end_j = region.stop
            cell = layout[i][j]
            if region.merged:
                cell = cell.merge(layout[end_i - 1][end_j - 1])
            usable = max(1, sum(widths[j:end_j]) - 12)
            self._emit(region.items, usable, height, cell=cell)
        self.table_count += 1

    def _emit(self, items, width, height, *, cell=None, full=False):
        for index, item in enumerate(sorted(items, key=lambda it: (it.rect.y0, it.rect.x0))):
            checkpoint()
            if isinstance(item, _Grid):
                self._table(item, width, height)
                continue
            if cell is None:
                paragraph = self.document.add_paragraph()
            else:
                paragraph = cell.add_paragraph() if index else cell.paragraphs[0]
            if isinstance(item, _Picture):
                self._picture(paragraph, item, width, height, full)
            else:
                for line_no, spans in enumerate(item.lines):
                    if line_no:
                        paragraph.add_run().add_break()
                    add_spans(paragraph, spans)

    def add_page(self, page, number):
        # Plan and render before changing the document. A failed analysis
        # must never leave both partial paragraphs and a complete page image.
        text = ''
        body = None
        reused = False
        reason = ''
        try:
            # In forced OCR mode this read only supplies the original text-layer
            # statistics. Never emit its content or build the editable layout.
            text = word_text(page.get_text('text')).strip()
            if self.mode in {'editable', 'ocr'} and not self.ocr_force:
                if not text:
                    raise _UsePageImage('未提取到文字，可先进行扫描件 OCR')
                if page.rotation:
                    raise _UsePageImage('含页面旋转')
                if '\ufffd' in text or len(text) > 60_000:
                    raise _UsePageImage('文字编码异常或内容过密')
                items, pictures, reused = _layout(page, prefer_scan_text=self.mode == 'ocr')
                for picture in pictures:
                    self._render(page, picture)
                body = items
        except (TaskCancelled, OSError, MemoryError):
            raise
        except _UsePageImage as exc:
            reason = str(exc)
        except Exception:
            # PyMuPDF may raise native layout exceptions. Only the analysis is
            # recoverable; a failed full-page render or DOCX write must surface.
            reason = '无法可靠识别版式'
        if self.mode == 'ocr' and (self.ocr_force or not text.replace('\ufffd', '').strip()):
            scan, reason = self._recognize_scan(page, number)
            if scan is not None:
                rect, rows = scan
                checkpoint()
                self._section(rect, False)
                for spans in rows:
                    checkpoint()
                    add_spans(self.document.add_paragraph(), spans)
                # emptyPages always describes the original PDF text layer.
                return bool(text)
        if body is None:
            image = _Picture(page.rect)
            self._render(page, image, full=True)
            self.image_pages.append(number)
            if reason:
                self._reasons.setdefault(reason, []).append(number)
            self._emit([image], *self._section(page.rect, True), full=True)
        else:
            self._emit(body, *self._section(page.rect, False))
            if reused:
                self.reused_pages.append(number)
            merged = sum(item.merge_count for item in body if isinstance(item, _Grid))
            if merged:
                self._merged_pages.append(number)
                self._merged_count += merged
        return bool(text)
