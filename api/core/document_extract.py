"""Bounded local text extraction with offsets into the actual indexed text."""
from __future__ import annotations

import codecs

from api.core.context import checkpoint

MAX_TEXT_BYTES = 8 * 1024 * 1024
MAX_CONTENT_CHARS = 2_000_000


def _text_prefix(path):
    with path.open('rb') as stream:
        raw = stream.read(MAX_TEXT_BYTES + 1)
    truncated = len(raw) > MAX_TEXT_BYTES
    raw = raw[:MAX_TEXT_BYTES]
    if raw.startswith((codecs.BOM_UTF32_LE, codecs.BOM_UTF32_BE)):
        encodings = ['utf-32']
    elif raw.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        encodings = ['utf-16']
    else:
        encodings = ['utf-8-sig', 'gb18030']
    for encoding in encodings:
        try:
            decoder = codecs.getincrementaldecoder(encoding)()
            return decoder.decode(raw, final=not truncated), truncated
        except UnicodeDecodeError:
            pass
    return raw.decode(encodings[0], errors='replace'), truncated


def _pdf(path, ocr):
    from PIL import Image

    from api.core.pdf_render import PdfPasswordError, open_document, raster_pixmap
    from api.ocr import OcrMixin

    try:
        with open_document(path, require_copy=True) as document:
            for page_number, page in enumerate(document, 1):
                checkpoint()
                text = page.get_text('text') or ''
                used_ocr = ocr and not text.strip()
                if used_ocr:
                    pixmap = raster_pixmap(page, 144)
                    with Image.frombytes('RGB', (pixmap.width, pixmap.height), pixmap.samples) as image:
                        del pixmap
                        lines, _, _ = OcrMixin._recognize_oriented(image, {'autoRotate': True})
                    text = '\n'.join(line['text'] for line in lines)
                yield text, {'page': page_number, 'ocr': used_ocr}
    except PdfPasswordError:
        # Batch indexing never stores credentials or reuses one file's password
        # for another. Report an individual failure without replacing old data.
        raise ValueError('该 PDF 需要打开密码或所有者密码。批量索引不接收密码，未更新此文件的索引') from None


def _workbook(path):
    from openpyxl import load_workbook

    workbook = load_workbook(path, read_only=True, data_only=True)
    try:
        for sheet in workbook.worksheets:
            yield sheet.title, {'sheet': sheet.title, 'sheetTitle': True}
            for row_number, row in enumerate(sheet.iter_rows(values_only=True), 1):
                # Keep leading empty cells. Tabs are reserved for actual column boundaries.
                text = '\t'.join('' if value is None else str(value).replace('\t', ' ') for value in row).rstrip('\t')
                yield text, {'sheet': sheet.title, 'row': row_number}
    finally:
        workbook.close()


def _word(path):
    from docx import Document
    from docx.oxml.ns import qn

    document = Document(str(path))
    paragraph, text, tab, br = (qn(tag) for tag in ('w:p', 'w:t', 'w:tab', 'w:br'))

    def fragments(element):
        for child in element:
            if child.tag == text:
                yield child.text or ''
            elif child.tag in {tab, br}:
                yield ' '
            elif child.tag != paragraph:
                yield from fragments(child)

    def paragraphs(root, **area):
        for number, item in enumerate(root.iter(paragraph), 1):
            yield ''.join(fragments(item)), {'paragraph': number, **area}

    yield from paragraphs(document.element.body)
    seen = set()
    for index, section in enumerate(document.sections, 1):
        for attr, name in (('header', '页眉'), ('footer', '页脚'), ('first_page_header', '首页页眉'),
                           ('first_page_footer', '首页页脚'), ('even_page_header', '偶数页页眉'),
                           ('even_page_footer', '偶数页页脚')):
            part = getattr(section, attr)
            if part.is_linked_to_previous or part._element in seen:
                continue
            seen.add(part._element)
            yield from paragraphs(part._element, area=f'第 {index} 节{name}')


def extract_located(path, options):
    extension = path.suffix.lower()
    ocr = extension == '.pdf' and bool(options.get('ocr'))
    truncated = False
    if extension == '.pdf':
        sections = _pdf(path, ocr)
    elif extension in {'.xlsx', '.xlsm'}:
        sections = _workbook(path)
    elif extension == '.docx':
        sections = _word(path)
    else:
        text, truncated = _text_prefix(path)
        sections = ((line, {'line': number}) for number, line in enumerate(text.splitlines(), 1))

    chunks, locations = [], []
    offset = 0
    try:
        for text, location in sections:
            checkpoint()
            if not text or not text.strip():
                continue
            text = text.replace('\x00', ' ')
            start = offset + int(bool(chunks))
            available = MAX_CONTENT_CHARS - start
            if available <= 0:
                truncated = True
                break
            chunk = text[:available]
            offset = start + len(chunk)
            locations.append({'start': start, 'end': offset, **location})
            chunks.append(chunk)
            if len(chunk) < len(text):
                truncated = True
                break
    finally:
        sections.close()
    return '\n'.join(chunks), {'ocr': ocr, 'truncated': truncated, 'cellTabs': True, 'locations': locations}
