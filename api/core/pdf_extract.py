"""Local extraction of text, embedded images and Word documents."""
from __future__ import annotations

import hashlib
import html
import re
from contextlib import closing, nullcontext
from tempfile import TemporaryFile

import fitz
from docx import Document
from docx.shared import Pt
from PIL import Image

from api.core.context import TaskCancelled, checkpoint, iter_progress, report_progress
from api.core.outputs import atomic_output, generated_name, write_output
from api.core.pdf_pages import output_stem, parse_page_spec, select_pages
from api.core.pdf_render import SourceChangedError, check_source, checked_output, open_document
from api.core.pdf_word import WordComposer, add_spans, word_text
from api.utils.validators import ensure_output_directory


def _paragraphs(page):
    for block in page.get_text('blocks', sort=True):
        # Image metadata in get_text('blocks') is not document text.
        if len(block) > 6 and block[6] == 0 and block[4].strip():
            yield block[4].strip()


def _page_text(page, mode):
    if mode == 'html':
        return '\n'.join('<p>' + html.escape(block).replace('\n', '<br>') + '</p>' for block in _paragraphs(page))
    if mode == 'markdown':
        # Plain PDF strings must not become Markdown links, HTML, etc.
        return '\n\n'.join(re.sub(r'([\\\x60*_{}\[\]()<>#+.!|~-])', r'\\\1', block)
                           for block in _paragraphs(page))
    if mode == 'blocks':
        return '\n\n'.join(_paragraphs(page))
    return page.get_text('text').strip()


def extract_text(source, options):
    signature = check_source(source, options.get('sourceSignature'))
    mode = str(options.get('textMode') or 'plain').lower()
    extension = {'markdown': '.md', 'html': '.html'}.get(mode, '.txt')
    preview, segments = '', []
    truncated = False
    empty_pages = processed = 0
    preview_only = bool(options.get('dryRun'))
    # This preview also returns the actual text, not just a rendered thumbnail.
    with open_document(source, options.get('password'), require_copy=True) as doc:
        pages = select_pages(doc.page_count, options)
        destination = None
        if options.get('saveFile', True) and not options.get('dryRun'):
            name = output_stem(options.get('outputName'), source.stem, extension, marker='_text')
            directory = ensure_output_directory(source, options.get('outputDir'), 'text')
            destination = directory / f'{name}{extension}'
        with (atomic_output(destination) if destination else nullcontext((None, None))) as (temporary, final):
            with (temporary.open('w', encoding='utf-8') if temporary else nullcontext()) as stream:
                if stream and mode == 'html':
                    stream.write('<!doctype html>\n<html lang="zh-CN"><meta charset="utf-8">'
                                 f'<title>{html.escape(source.stem)}</title><body>\n')
                for number in iter_progress(pages, '正在提取 PDF 文字'):
                    processed += 1
                    content = _page_text(doc.load_page(number - 1), mode)
                    if not content:
                        empty_pages += 1
                    if mode == 'html':
                        chunk = f'<section><h2>第 {number} 页</h2>\n{content}</section>\n\n'
                    elif mode == 'markdown':
                        chunk = f'## 第 {number} 页\n\n{content}\n\n'
                    else:
                        chunk = f'=== Page {number} ===\n{content}\n\n'
                    if stream:
                        stream.write(chunk)
                    if len(segments) < 10:
                        segments.append({'page': number, 'content': content[:4000] if options.get('dryRun') else content})
                    remaining = 12000 - len(preview)
                    preview += chunk[:remaining]
                    truncated |= len(chunk) > remaining
                    if preview_only and truncated:
                        break
                if stream and mode == 'html':
                    stream.write('</body></html>\n')
            check_source(source, signature)
    message = f'已预览 {processed} / {len(pages)} 页' if preview_only else f'已处理 {len(pages)} 页'
    if empty_pages:
        message += f'，其中 {empty_pages} 页未提取到文字，可尝试扫描件 OCR'
    return {
        'code': 0, 'msg': message, 'pages': len(pages), 'processedPages': processed, 'emptyPages': empty_pages,
        'preview': preview.rstrip(), 'previewTruncated': truncated, 'segments': segments,
        'output': str(final) if final else '', 'sourceSignature': signature,
    }


def _word_page(document, page, mode):
    if mode in {'html', 'markdown'}:
        content = _page_text(page, mode)
        if content:
            document.add_paragraph(word_text(content))
        return bool(content)
    flags = fitz.TEXTFLAGS_DICT & ~fitz.TEXT_PRESERVE_IMAGES
    found = False
    for block in page.get_text('dict', flags=flags, sort=True).get('blocks', []):
        paragraph = None
        for line in block.get('lines', []):
            spans = line.get('spans', [])
            if not any(span.get('text', '').strip() for span in spans):
                continue
            if paragraph is None:
                paragraph = document.add_paragraph()
                paragraph.paragraph_format.space_after = Pt(0)
            else:
                paragraph.add_run().add_break()
            found |= add_spans(paragraph, spans)
    return found


def export_word(source, options):
    """Keep the historical text-only workflow when no Word mode is supplied."""
    mode = str(options.get('pdfWordMode') or '').strip()
    if mode not in {'', 'editable', 'ocr', 'pageImages'}:
        raise ValueError('请选择可编辑文档、扫描页 OCR 或逐页图片模式')
    ocr_force = options.get('pdfOcrForce', False) if mode == 'ocr' else False
    if not isinstance(ocr_force, bool):
        raise ValueError('请指定是否重新识别所有选中页')
    expected = check_source(source, options.get('sourceSignature'))
    stem = output_stem(options.get('outputName'), source.stem, '.docx')
    result = Document()
    result.core_properties.title = word_text(source.name)
    result.core_properties.author = 'PPX'
    text_mode = str(options.get('textMode') or 'plain').lower()
    empty_pages = 0

    def save(path):
        checkpoint()
        with path.open('wb') as handle:
            result.save(handle)
        check_source(source, expected)

    with (TemporaryFile() if mode else nullcontext()) as stream:
        composer = WordComposer(result, stream, mode, ocr_force=ocr_force) if mode else None
        with open_document(source, options.get('password'), require_copy=True) as doc:
            spec = options.get('pageSpec')
            pages = (parse_page_spec(spec, doc.page_count) if spec is not None and str(spec).strip()
                     else range(1, doc.page_count + 1))
            progress = '正在提取文字并识别扫描页' if mode == 'ocr' else '正在转换 PDF 为 Word'
            if ocr_force:
                progress = '正在用本机 OCR 重新识别所有选中页'
            for position, number in enumerate(iter_progress(pages, progress)):
                try:
                    page = doc.load_page(number - 1)
                    if composer:
                        found = composer.add_page(page, number)
                    else:
                        if position:
                            result.add_page_break()
                        found = _word_page(result, page, text_mode)
                    if not found:
                        empty_pages += 1
                except TaskCancelled:
                    raise
                except Exception as exc:
                    raise ValueError(f'第 {number} 页转换失败：{exc}') from exc
        check_source(source, expected)
        if not composer and empty_pages == len(pages):
            raise ValueError('没有可提取的文字，请先使用扫描件 OCR，再导出 Word')
        report_progress(len(pages), len(pages), '正在写入 Word 文档')
        directory = ensure_output_directory(source, options.get('outputDir'), 'word')
        dest = write_output(directory / f'{stem}.docx', save)
    scan_report = {}
    if composer:
        message = f'已导出 {len(pages)} 页'
        if mode == 'ocr':
            scan_report = {
                'pdfOcrForce': ocr_force, 'reusedPages': composer.reused_pages,
                'ocrPages': composer.ocr_pages, 'lowConfidencePages': composer.low_confidence_pages,
                'ocrEmptyPages': composer.ocr_empty_pages, 'ocrFailedPages': composer.ocr_failed_pages,
            }
            if composer.reused_pages:
                message += f'，{len(composer.reused_pages)} 页沿用扫描件文字层'
            if composer.ocr_pages:
                message += f'，OCR 转成文字 {len(composer.ocr_pages)} 页'
            if composer.low_confidence_pages:
                message += f'，{len(composer.low_confidence_pages)} 页含待核对文字'
            if composer.ocr_empty_pages:
                message += f'，{len(composer.ocr_empty_pages)} 页未识别出文字'
            if composer.ocr_failed_pages:
                message += f'，{len(composer.ocr_failed_pages)} 页 OCR 失败'
        if composer.image_pages:
            message += f'，其中 {len(composer.image_pages)} 页以整页图片保留，文字不可编辑'
    else:
        message = '已生成可编辑的 Word 文本'
        if empty_pages:
            message += f'，其中 {empty_pages} 页未提取到文字'
    return {
        'code': 0, 'msg': message, 'output': str(dest), 'outputDir': str(directory),
        'emptyPages': empty_pages, 'selectedPages': len(pages),
        'tableCount': composer.table_count if composer else 0,
        'imageCount': composer.image_count if composer else 0,
        'imagePages': composer.image_pages if composer else [],
        'warnings': composer.warnings() if composer else [],
        **scan_report,
    }


def _embedded_image(pix, mask=None):
    if pix.colorspace is not None and pix.colorspace.n != 3:
        pix = fitz.Pixmap(fitz.csRGB, pix)
    if mask is not None and pix.alpha and pix.colorspace is not None:
        pix = fitz.Pixmap(pix, 0)
    if pix.n == 4:
        with closing(Image.frombytes('RGBa', (pix.width, pix.height), pix.samples)) as premultiplied:
            return premultiplied.convert('RGBA')
    image = Image.frombytes('RGB' if pix.n == 3 else 'L', (pix.width, pix.height), pix.samples)
    try:
        if mask is not None and mask.n == 1:
            with closing(Image.frombytes('L', (mask.width, mask.height), mask.samples)) as channel:
                if channel.size == image.size:
                    image.putalpha(channel)
                else:
                    with closing(channel.resize(image.size)) as resized:
                        image.putalpha(resized)
    except Exception:
        image.close()
        raise
    return image


def _image_key(info):
    return info['width'], info['height'], info['digest']


def _matching_references(page, occurrences, cache):
    """Use resources for mask lookup only, never as the list of images to export."""
    wanted = {_image_key(info) for _, info in occurrences}
    sizes = {key[:2] for key in wanted}
    matches = {}
    # PyMuPDF 1.24.9 get_image_info(xrefs=True) decodes the entire resource
    # dictionary for every page. Hash same-size candidates once per document.
    try:
        resources = page.get_images()
    except (RuntimeError, ValueError, TypeError):
        return matches
    for resource in resources:
        checkpoint()
        xref, mask, width, height = resource[:4]
        if not xref or (width, height) not in sizes:
            continue
        if xref not in cache:
            try:
                pix = fitz.Pixmap(page.parent, xref)
                cache[xref] = (pix.width, pix.height, pix.digest)
                del pix
            except (RuntimeError, ValueError, TypeError):
                # An unused resource may be invalid. The drawn block can still
                # supply its own pixels if no matching reference is available.
                cache[xref] = None
        key = cache[xref]
        if key in wanted:
            matches.setdefault(key, {}).setdefault(mask, xref)
    return matches


def _drawn_block(page, info, blocks):
    """Inline images have no xref. Match only a block from this page and position."""
    if not blocks:
        data = page.get_text('dict', flags=fitz.TEXT_PRESERVE_IMAGES, clip=fitz.INFINITE_RECT())
        blocks.update({block['number']: block for block in data['blocks'] if block.get('type') == 1})
    def agrees(candidate):
        return (candidate and candidate.get('image') and candidate['width'] == info['width']
                and candidate['height'] == info['height'] and tuple(candidate['bbox']) == tuple(info['bbox']))

    block = blocks.get(info['number'])
    if agrees(block):
        return block
    # Text outside the crop can change the block numbering with INFINITE_RECT.
    alternatives = [candidate for candidate in blocks.values() if agrees(candidate)]
    if len(alternatives) != 1:
        raise ValueError('未找到与当前绘制位置对应的内嵌位图')
    return alternatives[0]


def _write_image(image, filename, image_format, source, signature):
    def save(target):
        if image_format == 'JPEG' and 'A' in image.getbands():
            with closing(Image.new('RGB', image.size, 'white')) as flattened, closing(image.getchannel('A')) as alpha:
                flattened.paste(image, mask=alpha)
                flattened.save(target, format='JPEG', quality=95)
        else:
            params = {'quality': 95} if image_format in {'JPEG', 'WEBP'} else {}
            image.save(target, format=image_format, **params)
    return checked_output(filename, source, signature, save)


def _safe_image_size(width, height):
    return width > 0 and height > 0 and width * height <= 48_000_000


def _check_mask(doc, xref):
    if not xref:
        return
    width, height = (doc.xref_get_key(xref, key) for key in ('Width', 'Height'))
    if width[0] != 'int' or height[0] != 'int' or not _safe_image_size(int(width[1]), int(height[1])):
        raise ValueError('透明蒙版的像素尺寸异常或超过 4,800 万像素')


def extract_images(source, options, extension, image_format):
    signature = check_source(source, options.get('sourceSignature'))
    minimum_width = int(options.get('minWidth') or 0)
    minimum_height = int(options.get('minHeight') or 0)
    exported, failures = [], []
    seen = set()
    cache = {}
    duplicates = filtered = inline = outside = 0
    stopped = False
    with open_document(source, options.get('password'), require_copy=True) as doc:
        pages = select_pages(doc.page_count, options)
        directory = ensure_output_directory(source, options.get('outputDir'), 'images')
        for number in iter_progress(pages, '正在提取 PDF 内嵌图片'):
            blocks, block = {}, None
            try:
                check_source(source, signature)
                page = doc.load_page(number - 1)
                # Image bboxes use unrotated page coordinates. Exclude paint
                # commands wholly outside the visible crop of a rotated page.
                bounds = page.rect * page.derotation_matrix
                wanted = []
                oversized = False
                # hashes=True decodes every bitmap on this page, including
                # those later discarded by size or crop filters. Read metadata
                # first, before requesting any full-resolution pixel digests.
                for index, info in enumerate(page.get_image_info(), 1):
                    checkpoint()
                    if not _safe_image_size(info['width'], info['height']):
                        oversized = True
                    rect = fitz.Rect(info['bbox'])
                    if rect.is_infinite or not rect.intersects(bounds):
                        outside += 1
                    elif info['width'] < minimum_width or info['height'] < minimum_height:
                        filtered += 1
                    else:
                        wanted.append(index)
                if not wanted:
                    continue
                if oversized:
                    raise ValueError('页面含尺寸异常或超过 4,800 万像素的位图，已跳过该页，请降低分辨率后整页转图')
                images = page.get_image_info(hashes=True)
                occurrences = [(index, images[index - 1]) for index in wanted]
                references = _matching_references(page, occurrences, cache)
            except TaskCancelled:
                raise
            except SourceChangedError as exc:
                failures.append({'input': f'第 {number} 页', 'error': str(exc)})
                stopped = True
                break
            except Exception as exc:
                failures.append({'input': f'第 {number} 页', 'error': str(exc)})
                continue
            for index, info in occurrences:
                checkpoint()
                try:
                    key = _image_key(info)
                    matches = references.get(key, {})
                    if len(matches) > 1:
                        # The same base pixels can belong to different masks.
                        # Do not apply transparency from an unrelated resource.
                        raise ValueError('同一底图对应多个透明蒙版，无法确认当前图片的透明度')
                    if matches:
                        mask, xref = next(iter(matches.items()))
                        identity = ('xref', xref, mask)
                    else:
                        block = _drawn_block(page, info, blocks)
                        mask_key = hashlib.sha256(block['mask']).digest() if block.get('mask') else None
                        identity = ('inline', key, mask_key)
                    if options.get('deduplicateImages') and identity in seen:
                        duplicates += 1
                        continue
                    if matches:
                        _check_mask(doc, mask)
                        image = _embedded_image(fitz.Pixmap(doc, xref), fitz.Pixmap(doc, mask) if mask else None)
                    else:
                        image = _embedded_image(fitz.Pixmap(block['image']),
                                                fitz.Pixmap(block['mask']) if block.get('mask') else None)
                    # PIL's image context manager closes files but can retain
                    # the decoded pixels until the next image is allocated.
                    with closing(image):
                        checkpoint()
                        filename = directory / generated_name(source.stem, f'_p{number}_{index}', f'.{extension}')
                        dest = _write_image(image, filename, image_format, source, signature)
                    if options.get('deduplicateImages'):
                        seen.add(identity)
                    if not matches:
                        inline += 1
                    exported.append(str(dest))
                except TaskCancelled:
                    raise
                except SourceChangedError as exc:
                    failures.append({'input': f'第 {number} 页图片 {index}', 'error': str(exc)})
                    stopped = True
                    break
                except Exception as exc:
                    checkpoint()
                    failures.append({'input': f'第 {number} 页图片 {index}', 'error': str(exc)})
            if stopped:
                break
    message = f'已提取 {len(exported)} 张图片'
    if stopped:
        message += f'，已停止处理其余图片。{failures[-1]["error"]}'
    elif failures:
        message += f'，{len(failures)} 项失败，{failures[0]["input"]}：{failures[0]["error"]}'
    elif not exported:
        message = '所选页面没有符合尺寸条件的图片' if filtered else '所选页面没有可提取的位图'
    return {
        'code': 0 if exported or not failures else -1,
        'msg': message, 'files': exported, 'count': len(exported), 'outputDir': str(directory),
        'filtered': filtered, 'duplicates': duplicates, 'inlineCount': inline, 'outsidePage': outside,
        'failures': failures, 'partial': bool(exported and failures),
    }
