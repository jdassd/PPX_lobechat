"""Render selected PDF pages into one locally generated image archive."""
from __future__ import annotations

from pathlib import Path
from time import localtime
from zipfile import ZIP_STORED, ZipFile, ZipInfo

from api.core.context import checkpoint, iter_progress
from api.core.outputs import generated_name, write_output
from api.core.pdf_pages import parse_page_spec, positive_int
from api.core.pdf_render import check_source, open_document, raster_pixmap


def _encode_page(page, image_format, dpi):
    pixmap = raster_pixmap(page, dpi)
    checkpoint()
    pixmap.set_dpi(dpi, dpi)
    data = pixmap.tobytes('png') if image_format == 'png' else pixmap.tobytes('jpeg', jpg_quality=92)
    if not data:
        raise ValueError(f'第 {page.number + 1} 页未生成有效图片')
    return data


def _write_member(archive, name, data):
    # PNG and JPEG are already compressed. Stream a single encoded page with
    # cancellation points and without creating any loose files on disk.
    entry = ZipInfo(name, localtime()[:6])
    entry.compress_type = ZIP_STORED
    entry.file_size = len(data)
    chunk = 1024 * 1024
    with archive.open(entry, 'w') as stream, memoryview(data) as buffer:
        for start in range(0, len(buffer), chunk):
            checkpoint()
            stream.write(buffer[start:start + chunk])


def export_pdf_images(source, output_dir, target, dpi=150, spec='', signature=None, password=None):
    """Publish a single .png.zip or .jpg.zip only after every selected page is ready."""
    image_format = str(target or '').strip().lower()
    if image_format == 'jpeg':
        image_format = 'jpg'
    if image_format not in {'png', 'jpg'}:
        raise ValueError('PDF 页面图片仅支持 PNG 或 JPG 格式')
    dpi = positive_int(dpi, '图片分辨率', 150)
    if not 72 <= dpi <= 600:
        raise ValueError('图片分辨率需为 72 至 600 之间的整数，单位为 DPI')
    if spec is not None and not isinstance(spec, str):
        raise ValueError('页码范围应为文字，例如 1-3,5')
    spec = (spec or '').strip()
    source = Path(source).expanduser()
    checkpoint()
    expected = check_source(source, signature)
    entry = {'engine': 'PPX', 'imageFormat': image_format, 'dpi': dpi, 'warnings': []}

    def write(temporary):
        with open_document(source, password, require_copy=True) as document:
            checkpoint()
            check_source(source, expected)
            total = document.page_count
            pages = parse_page_spec(spec, total) if spec else range(1, total + 1)
            entry.update(sourcePages=total, selectedPages=len(pages), imageCount=len(pages))
            # MuPDF 1.24.8 implements needs_pass by trying the empty password.
            # Do not re-authenticate an already unlocked document mid-export.
            if document.metadata.get('encryption'):
                entry['warnings'].append(f'{source.name} 受密码保护，导出的 ZIP 和图片未加密。')
            digits = max(3, len(str(len(pages))))
            page_digits = max(3, len(str(total)))
            with ZipFile(temporary, 'x', compression=ZIP_STORED, allowZip64=True) as archive:
                progress = iter_progress(pages, '正在导出 PDF 页面图片')
                for index, number in enumerate(progress, 1):
                    # Keep the original whole-document naming scheme. For
                    # custom selections record both sequence and source page.
                    name = f'page-{index:0{digits}d}'
                    if spec:
                        name += f'_p{number:0{page_digits}d}'
                    _write_member(archive, f'{name}.{image_format}',
                                  _encode_page(document[number - 1], image_format, dpi))
        checkpoint()
        check_source(source, expected)

    archive = Path(output_dir) / generated_name(source.stem, f'.{image_format}', '.zip')
    path = write_output(archive, write)
    return {'outputs': [{**entry, 'path': str(path), 'fileName': path.name}]}
