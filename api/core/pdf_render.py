"""PDF drawing and compression primitives. All writes stay inside atomic_output."""
from __future__ import annotations

import base64
import math
import shutil
from contextlib import ExitStack, contextmanager

import fitz

from api.core.context import checkpoint, iter_progress
from api.core.outputs import atomic_output
from api.core.pdf_access import open_pdf


def signature(source):
    stat = source.stat()
    return f'{stat.st_size}:{stat.st_mtime_ns}'


class SourceChangedError(ValueError):
    """A previously inspected document can no longer supply the chosen pages."""


class PdfPasswordError(ValueError):
    """The supplied credentials do not permit reading or copying this PDF."""


def check_source(source, expected):
    try:
        current = signature(source)
    except OSError as exc:
        if not expected:
            raise
        raise SourceChangedError(f'{source.name} 已无法读取，请重新载入后再生成') from exc
    if expected and expected != current:
        raise SourceChangedError(f'{source.name} 已改变，请重新载入或检查后再生成')
    return current


def checked_output(destination, source, expected, writer, *, source_check=check_source):
    """Keep changes during a long save from reaching the published copy."""
    with atomic_output(destination) as (temporary, final):
        source_check(source, expected)
        writer(temporary)
        source_check(source, expected)
    return final


@contextmanager
def open_document(source, password=None, *, require_copy=False, require_owner=False):
    """Check the PDF credentials for reading, extraction or changing protection."""
    with open_pdf(source) as doc:
        access = None
        if doc.needs_pass or require_owner:
            access = doc.authenticate(str(password or ''))
            # Security copies replace the original encryption settings. A PDF
            # with only an owner password has needs_pass=False but returns 2
            # for an empty user password. 1 = plain, 4 = owner, 6 = both.
            if require_owner and access not in (1, 4, 6):
                raise PdfPasswordError('生成安全副本需要所有者权限，请在源文件密码栏填写原 PDF 的所有者密码')
            if not access:
                if password:
                    raise PdfPasswordError('PDF 密码错误，请检查后重试')
                raise PdfPasswordError('PDF 已加密，请提供打开密码后重试')
        if not doc.is_pdf or doc.page_count < 1:
            raise ValueError('PDF 无有效页面')
        if require_copy and not (doc.permissions & fitz.PDF_PERM_COPY):
            # An owner-only PDF opens without prompting. MuPDF does not enforce
            # the copy flag itself. 4 = owner, 6 = matching user/owner passwords.
            if access is None:
                access = doc.authenticate(str(password or ''))
            if access not in (4, 6):
                raise PdfPasswordError('该 PDF 限制复制内容，请在 PDF 密码栏填写所有者密码后重试')
        yield doc


def page_thumbnail(page, width):
    checkpoint()
    scale = min(width / max(page.rect.width, 1), width * 2 / max(page.rect.height, 1))
    pix = page.get_pixmap(matrix=fitz.Matrix(scale, scale), alpha=False)
    encoded = base64.b64encode(pix.tobytes('jpeg', jpg_quality=72)).decode('ascii')
    return {
        'page': page.number + 1, 'rotation': page.rotation,
        'width': round(page.rect.width, 2), 'height': round(page.rect.height, 2),
        'preview': f'data:image/jpeg;base64,{encoded}',
    }


def raster_pixmap(page, dpi):
    """Render one page with a bounded working set, including unusual paper sizes."""
    scale = dpi / 72
    width, height = page.rect.width * scale, page.rect.height * scale
    if not (0 < width <= 65500 and 0 < height <= 65500) or math.ceil(width) * math.ceil(height) > 48_000_000:
        raise ValueError(f'第 {page.number + 1} 页按当前 DPI 生成的图片尺寸不合适，请降低分辨率')
    pix = page.get_pixmap(matrix=fitz.Matrix(scale, scale), colorspace=fitz.csRGB, alpha=False)
    if max(pix.width, pix.height) > 65500 or pix.width * pix.height > 48_000_000:
        raise ValueError(f'第 {page.number + 1} 页图片过大，请降低分辨率')
    return pix


def write_raster_pdf(temporary, count, label, render):
    """Stage bounded batches in the same unpublished PDF, never in the original."""
    with ExitStack() as active:
        document = active.enter_context(open_pdf())
        staged = 0
        committed = False
        for index in iter_progress(range(count), label):
            rect, encoded, decoded_size = render(index)
            checkpoint()
            page = document.new_page(width=rect.width, height=rect.height)
            page.insert_image(page.rect, stream=encoded)
            # Non-JPEG images can occupy their decoded size until deflation.
            staged += max(len(encoded), decoded_size)
            del page, encoded
            last = index + 1 == count
            if not last and staged < 32 * 1024 * 1024 and (index + 1) % 24:
                continue
            checkpoint()
            if committed:
                document.save(str(temporary), incremental=True, deflate=True, encryption=fitz.PDF_ENCRYPT_KEEP)
            else:
                document.save(str(temporary), deflate=True)
                committed = True
            if not last:
                active.close()
                checkpoint()
                document = active.enter_context(open_pdf(str(temporary)))
                staged = 0


def _compress_large_images(doc):
    """Recompress only ordinary, unmasked 8-bit images, once per PDF object."""
    replaced = 0
    visited = set()
    for index in iter_progress(range(doc.page_count), '正在优化 PDF 中的图片'):
        page = doc.load_page(index)
        for item in page.get_images(full=True):
            checkpoint()
            xref, smask, width, height, depth, space = item[:6]
            if not xref or xref in visited:
                continue
            visited.add(xref)
            if smask or depth != 8 or space not in {'DeviceRGB', 'DeviceGray'}:
                continue
            if not 500_000 <= width * height <= 24_000_000:
                continue
            if set(doc.xref_get_keys(xref)) & {'Mask', 'SMask', 'ImageMask', 'SMaskInData', 'Decode', 'OC', 'Alternates'}:
                continue
            kind, length = doc.xref_get_key(xref, 'Length')
            if kind != 'int' or int(length) < 100_000:
                continue
            pix = fitz.Pixmap(doc, xref)
            if pix.alpha or pix.n not in {1, 3}:
                del pix
                continue
            encoded = pix.tobytes('jpeg', jpg_quality=82)
            del pix
            if len(encoded) < int(length) * 0.9:
                page.replace_image(xref, stream=encoded)
                replaced += 1
            del encoded
    return replaced


def compress_pdf(source, dest, options):
    mode = options.get('mode') or 'medium'
    presets = {'low': (280, 92), 'medium': (200, 88), 'high': (130, 82)}
    before = check_source(source, options.get('sourceSignature'))
    size = source.stat().st_size
    recompressed = 0
    kept_original = False
    dpi = None
    with open_document(source, options.get('password')) as doc:
        count = doc.page_count
        with atomic_output(dest) as (temporary, final):
            if mode == 'preserve':
                if options.get('recompressImages'):
                    recompressed = _compress_large_images(doc)
                checkpoint()
                doc.save(str(temporary), garbage=4, deflate=True, deflate_images=True,
                         deflate_fonts=True, use_objstms=1, encryption=fitz.PDF_ENCRYPT_KEEP)
                if temporary.stat().st_size >= size:
                    # Retain the workflow's output contract without increasing file size.
                    shutil.copyfile(source, temporary)
                    kept_original = True
                    recompressed = 0
            else:
                if mode == 'custom':
                    dpi, quality = max(72, min(400, int(options.get('customDpi') or 200))), 90
                elif mode in presets:
                    dpi, quality = presets[mode]
                else:
                    raise ValueError('不支持的 PDF 压缩方式')
                def render(index):
                    page = doc.load_page(index)
                    pix = raster_pixmap(page, dpi)
                    return page.rect, pix.tobytes('jpeg', jpg_quality=quality), 0

                write_raster_pdf(temporary, count, '正在生成图像版 PDF', render)
            check_source(source, before)
    result_size = final.stat().st_size
    reduction = round((size - result_size) * 100 / size, 2)
    if kept_original:
        message = '优化后未变小，已保留原内容的等大副本'
    elif result_size > size:
        message = f'图像版 PDF 比原件增大 {abs(reduction):g}%，建议改用保留文字模式'
    else:
        message = f'已生成 {count} 页 PDF，体积减少 {reduction:g}%'
    return {
        'code': 0, 'msg': message, 'output': str(final), 'mode': mode, 'dpi': dpi,
        'pageCount': count, 'originalSize': size, 'outputSize': result_size,
        'reductionPercent': reduction, 'keptOriginal': kept_original, 'recompressedImages': recompressed,
    }


def add_page_numbers(doc, options):
    skip = int(options.get('pageNumberSkip') or 0)
    if skip < 0 or skip >= doc.page_count:
        raise ValueError('跳过的封面页数必须小于实际导出页数')
    start = options.get('pageNumberStart')
    start = int(start) if start not in (None, '') else 1
    size = max(6, min(float(options.get('pageNumberSize') or 10), 48))
    position = str(options.get('pageNumberPosition') or 'bottom-center')
    align = fitz.TEXT_ALIGN_CENTER
    if position.endswith('left'):
        align = fitz.TEXT_ALIGN_LEFT
    elif position.endswith('right'):
        align = fitz.TEXT_ALIGN_RIGHT
    for index in range(skip, doc.page_count):
        checkpoint()
        page = doc.load_page(index)
        width, height = page.rect.width, page.rect.height
        margin = min(width * 0.1, 20)
        top = min(12, height * 0.05)
        if not position.startswith('top'):
            top = height - top - size * 1.8
        box = fitz.Rect(margin, top, width - margin, top + size * 1.8)
        value = str(start + index - skip)
        if options.get('pageNumberFormat') == 'total':
            value += f' / {doc.page_count - skip}'
        # PyMuPDF drawing coordinates refer to the unrotated page.
        if not page.rect.contains(box) or page.insert_textbox(
            box * page.derotation_matrix, value, fontsize=size, fontname='helv',
            color=(0.25, 0.25, 0.25), align=align, rotate=page.rotation, overlay=True,
        ) < 0:
            raise ValueError(f'导出第 {index + 1} 页放不下页码，请调小字号')


def add_watermark(page, text, opacity, size, angle):
    vertical = angle in {90, 270}
    width, height = page.rect.width, page.rect.height
    band = min((width if vertical else height) * 0.9, size * 2.2)
    if vertical:
        box = fitz.Rect((width - band) / 2, height * 0.05, (width + band) / 2, height * 0.95)
    else:
        box = fitz.Rect(width * 0.05, (height - band) / 2, width * 0.95, (height + band) / 2)
    result = page.insert_textbox(
        box * page.derotation_matrix, text, fontsize=size, fontname='china-s',
        color=(0.55, 0.08, 0.08), align=fitz.TEXT_ALIGN_CENTER,
        rotate=(page.rotation + angle) % 360, overlay=True,
        fill_opacity=opacity, stroke_opacity=opacity,
    )
    if result < 0:
        raise ValueError(f'第 {page.number + 1} 页放不下水印，请缩短文字或调小字号')
