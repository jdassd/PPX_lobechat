"""Paper layouts for ordered images, with single-page previews and bounded batches."""
from __future__ import annotations

import base64
import hashlib
import io
import json
import math
import re
from contextlib import ExitStack
from pathlib import Path

import fitz
from PIL import Image

from api.core.context import checkpoint, iter_progress
from api.core.image_render import FIRST_FRAME, image_revision, number, opaque_rgb, output_name, read_image
from api.core.outputs import atomic_output, generated_name
from api.core.pdf_access import open_pdf

_MM_PER_PIXEL = 25.4 / 300
_PT_PER_MM = 72 / 25.4
_PAPERS = {
    'a4': (210, 297), 'a5': (148, 210), 'a3': (297, 420),
    'letter': (215.9, 279.4), 'square': (254, 254), 'slide_16_9': (297, 297 * 9 / 16)
}
_GRIDS = {1: (1, 1), 2: (1, 2), 4: (2, 2), 6: (2, 3), 9: (3, 3)}


def _paper(options):
    key = str(options.get('pageSize') or 'a4').lower()
    if key == 'custom':
        width = number(options, 'customWidth', 2480, 300, 30000) * _MM_PER_PIXEL
        height = number(options, 'customHeight', 3508, 300, 30000) * _MM_PER_PIXEL
    elif key in _PAPERS:
        width, height = _PAPERS[key]
    else:
        raise ValueError('不支持该纸张规格')
    orientation = str(options.get('orientation') or 'auto').lower()
    if orientation == 'portrait':
        width, height = sorted((width, height))
    elif orientation == 'landscape':
        width, height = sorted((width, height), reverse=True)
    elif orientation != 'auto':
        raise ValueError('页面方向应为纸张原方向、横向或纵向')
    count = number(options, 'perPage', 1, 1, 9)
    if count not in _GRIDS:
        raise ValueError('每页支持放置 1、2、4、6 或 9 张图片')
    columns, rows = _GRIDS[count]
    if width > height:
        columns, rows = rows, columns
    if options.get('marginMm') not in (None, '') or options.get('gapMm') not in (None, ''):
        margin = number(options, 'marginMm', 8, 0, 2540, integer=False)
        gap = number(options, 'gapMm', 4, 0, 2540, integer=False)
    else:
        # Legacy options specify a 300-DPI inset on each side of every cell.
        margin = number(options, 'margin', 36, 0, 30000) * _MM_PER_PIXEL
        gap = 2 * margin
    cell_width = (width - margin * 2 - gap * (columns - 1)) / columns
    cell_height = (height - margin * 2 - gap * (rows - 1)) / rows
    if min(cell_width, cell_height) < _MM_PER_PIXEL:
        raise ValueError('页边距或图片间距过大，纸张没有足够的排版空间')
    quality = str(options.get('paperQuality') or 'standard')
    if quality not in ('standard', 'small', 'graphics'):
        raise ValueError('图片排版质量请选择标准、较小体积或清晰图文')
    return {'pageSize': key, 'pageWidthMm': width, 'pageHeightMm': height,
            'paperQuality': quality, 'imageDpi': 150 if quality == 'small' else 300,
            'orientation': 'landscape' if width > height else 'portrait', 'perPage': count,
            'columns': columns, 'rows': rows, 'marginMm': margin, 'gapMm': gap,
            'cellWidthMm': cell_width, 'cellHeightMm': cell_height}


def _page_state(paths, layout):
    # A signature covers just the page actually inspected, including its
    # source order. Destination and filename do not change the rendering.
    versions = [image_revision(path) for path in paths]
    data = json.dumps([layout, versions], sort_keys=True).encode('utf-8')
    return versions, hashlib.sha256(data).hexdigest()


def _draw_page(document, paths, layout, warnings, versions=None):
    page = document.new_page(width=layout['pageWidthMm'] * _PT_PER_MM,
                             height=layout['pageHeightMm'] * _PT_PER_MM)
    width, height = layout['cellWidthMm'], layout['cellHeightMm']
    density = layout['imageDpi'] / 25.4
    limits = (max(1, round(width * density)), max(1, round(height * density)))
    quality = layout['paperQuality']
    byte_count = 0
    for index, path in enumerate(paths):
        checkpoint()
        row, column = divmod(index, layout['columns'])
        left = layout['marginMm'] + column * (width + layout['gapMm'])
        top = layout['marginMm'] + row * (height + layout['gapMm'])
        rect = fitz.Rect(left * _PT_PER_MM, top * _PT_PER_MM,
                         (left + width) * _PT_PER_MM, (top + height) * _PT_PER_MM)
        try:
            expected = versions[index] if versions else None
            with read_image(path, mode='auto', expected=expected, decode_limit=limits) as (image, animated):
                if animated and FIRST_FRAME not in warnings:
                    warnings.append(FIRST_FRAME)
                image.thumbnail(limits, Image.Resampling.LANCZOS)
                data = io.BytesIO()
                rgb = opaque_rgb(image)
                try:
                    if quality == 'graphics':
                        rgb.save(data, format='PNG', exif=b'', icc_profile=None)
                        # PNG may become raw RGB in the PDF until deflation.
                        byte_count += max(data.tell(), rgb.width * rgb.height * 3)
                    else:
                        small = quality == 'small'
                        rgb.save(data, format='JPEG', quality=80 if small else 95,
                                 subsampling=2 if small else 0)
                        byte_count += data.tell()
                finally:
                    if rgb is not image:
                        rgb.close()
        except (OSError, ValueError) as exc:
            raise ValueError(f'无法排版图片「{path.name}」：{exc}') from exc
        checkpoint()
        page.insert_image(rect, stream=data.getvalue(), keep_proportion=True)
    return page, byte_count


def images_to_pdf(files, options):
    layout = _paper(options)
    count = len(files)
    per_page = layout['perPage']
    pages = math.ceil(count / per_page)
    output = Path(options.get('outputDir') or files[0].parent / 'image_pdf').expanduser()
    if not options.get('dryRun') and output.exists() and not output.is_dir():
        raise ValueError('指定的输出路径不是目录')
    fallback = generated_name(files[0].stem, '_merge', '.pdf')
    filename = output_name(options.get('outputName'), fallback, 'pdf')
    warnings = []
    result = {**layout, 'pages': pages, 'count': count, 'warnings': warnings,
              'outputDir': str(output), 'outputName': filename}
    if options.get('dryRun'):
        # The preview uses exactly the export placement and encoding, but it
        # never allocates pages for the rest of the queue or creates a folder.
        try:
            selected = number(options, 'previewPage', 1, 1, pages)
        except ValueError as exc:
            raise ValueError(f'预览页码应为 1 至 {pages} 之间的整数') from exc
        start = (selected - 1) * per_page
        paths = files[start:start + per_page]
        versions, fingerprint = _page_state(paths, layout)
        with open_pdf() as document:
            page, _ = _draw_page(document, paths, layout, warnings, versions)
            scale = min(3, 1250 / max(page.rect.width, page.rect.height))
            pixmap = page.get_pixmap(matrix=fitz.Matrix(scale, scale), alpha=False)
            data = base64.b64encode(pixmap.tobytes('png')).decode('ascii')
            result.update(dryRun=True, preview='data:image/png;base64,' + data,
                          previewCount=len(paths), previewPage=selected, pageFingerprint=fingerprint)
        return result

    checked = options.get('imagePageFingerprints') or {}
    if not isinstance(checked, dict) or any(
            not isinstance(key, str) or not re.fullmatch(r'[1-9][0-9]{0,8}', key) or int(key) > pages
            or not isinstance(value, str) or not re.fullmatch(r'[0-9a-f]{64}', value)
            for key, value in checked.items()):
        raise ValueError('图片预览记录与当前页数不符，请更新排版预览')
    with atomic_output(output / filename) as (temporary, final), ExitStack() as active_pdf:
        document = active_pdf.enter_context(open_pdf())
        staged_bytes = 0
        committed = False
        for page_index in iter_progress(range(pages), '正在排版图片'):
            start = page_index * per_page
            paths = files[start:start + per_page]
            versions = None
            page_number = page_index + 1
            expected = checked.get(str(page_number))
            if expected:
                versions, current = _page_state(paths, layout)
                if current != expected:
                    raise ValueError(f'第 {page_number} 页的源图或排版已变化，请更新该页预览后再导出')
            _, size = _draw_page(document, paths, layout, warnings, versions)
            staged_bytes += size
            is_last = page_index + 1 == pages
            # Keep compressed images for a bounded run of pages, then reopen
            # the temporary PDF and continue via an incremental save.
            if is_last or staged_bytes >= 32 * 1024 * 1024 or (page_index + 1) % 24 == 0:
                checkpoint()
                if committed:
                    document.save(document.name, incremental=True, encryption=fitz.PDF_ENCRYPT_KEEP,
                                  deflate=True)
                else:
                    document.save(str(temporary), deflate=True)
                    committed = True
                if not is_last:
                    active_pdf.close()
                    document = active_pdf.enter_context(open_pdf(str(temporary)))
                    staged_bytes = 0
    result.update(file=str(final), files=[str(final)], outputName=final.name, checkedPages=len(checked))
    return result
