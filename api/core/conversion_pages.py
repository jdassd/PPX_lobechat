"""Page choices for a conversion queue, without changing the source documents."""
from __future__ import annotations

import os
import shutil
import tempfile
from pathlib import Path

from api.core.context import checkpoint
from api.core.office_pdf import FILTERS, render_office_pdf
from api.core.outputs import write_output
from api.core.pdf_pages import parse_page_spec
from api.core.pdf_render import check_source, open_document

# WPS-specific extensions use the external engine, whose bundled CLI shares
# the selected LibreOffice. OFD has a separate implementation in the CLI.
_OFFICE_PARTS = {
    **{ext: name.split('_', 1)[0] for ext, name in FILTERS.items()},
    **dict.fromkeys(('wps', 'wpt', 'wpd'), 'writer'),
    **dict.fromkeys(('et', 'ett'), 'calc'),
    **dict.fromkeys(('dps', 'dpt'), 'impress'),
}
OFFICE_SOURCES = frozenset(_OFFICE_PARTS) | {'ofd'}
PDF_NATIVE_TARGETS = ('docx', 'xlsx', 'png', 'jpg')
PDF_WORD_MODES = ('engine', 'editable', 'ocr', 'pageImages')
PDF_EXCEL_MODES = ('engine', 'tables', 'pages', 'stack', 'ocr')
PDF_IMAGE_MODES = ('engine', 'render')


def missing_office_components(runtime, command, inputs):
    """Only rule out components absent from a known, shared installation."""
    if not command or runtime.get('mode') == 'installed':
        return {}
    missing = {_OFFICE_PARTS[ext] for ext in FILTERS if ext not in inputs}
    return {ext: part.title() for ext, part in _OFFICE_PARTS.items() if part in missing}


def native_pdf_conversion(source, output_dir, target, options, spec, signature, password, engine_available):
    """Choose explicitly. A saved engine choice must not silently change on replay."""
    if target == 'docx':
        mode = options.get('pdfWordMode') or ('engine' if engine_available else 'editable')
        if mode not in PDF_WORD_MODES:
            raise ValueError('请指定有效的 PDF 转 Word 模式')
        if mode != 'engine':
            return export_pdf_word(source, output_dir, mode, spec, signature, password,
                                   ocr_force=options.get('pdfOcrForce', False))
    elif target == 'xlsx':
        mode = options.get('pdfExcelMode') or ('engine' if engine_available else 'tables')
        if mode not in PDF_EXCEL_MODES:
            raise ValueError('请指定有效的 PDF 转 Excel 模式')
        if mode != 'engine':
            from api.core.pdf_excel import export_pdf_excel
            return export_pdf_excel(source, output_dir, mode, spec, signature, password)
    elif target in ('png', 'jpg', 'jpeg'):
        mode = options.get('pdfImageMode') or ('engine' if engine_available else 'render')
        if mode not in PDF_IMAGE_MODES:
            raise ValueError('请指定有效的 PDF 转图片模式')
        if mode == 'render':
            from api.core.pdf_page_archive import export_pdf_images
            return export_pdf_images(source, output_dir, target, options.get('pdfImageDpi', 150),
                                     spec, signature, password)
    return None


def page_options(source, target, options, custom):
    row = custom.get(os.path.normcase(str(source))) or {}
    extension = source.suffix.lower().lstrip('.')
    is_pdf = extension == 'pdf' and target != 'zip'
    if not is_pdf and not (target == 'pdf' and extension in OFFICE_SOURCES):
        if row.get('pageSpec') or row.get('password'):
            raise ValueError('当前格式不支持选页或打开密码，请清空设置或更换目标格式')
        return '', None, ''
    spec = row.get('pageSpec', options.get('pdfPageSpec'))
    if spec is not None and not isinstance(spec, str):
        raise ValueError('页码范围应为文字，例如 1-3,5')
    return (spec or '').strip(), row.get('sourceSignature'), row.get('password') if is_pdf else ''


def _write_selection(document, destination, spec):
    numbers = parse_page_spec(spec, document.page_count) if spec else range(1, document.page_count + 1)
    checkpoint()
    if spec:
        document.select([number - 1 for number in numbers])
    checkpoint()
    document.save(str(destination), garbage=3, deflate=True)
    return len(numbers)


def select_pdf_pages(source, destination, spec, expected=None, password=None):
    """Write only to an unpublished staging path; invalid requests never fall back to all pages."""
    signature = check_source(source, expected)
    with open_document(source, password, require_copy=True) as document:
        count = _write_selection(document, destination, spec)
    check_source(source, signature)
    return count


def prepare_engine_input(source, staging, spec, signature, password=None, *, target=''):
    if source.suffix.lower() != '.pdf':
        return source, None
    if target == 'zip':
        # Archiving the original bytes must preserve all existing protection.
        if spec or password:
            raise ValueError('打包 ZIP 时会保留 PDF 原件，请清空页码和密码设置')
        if signature:
            check_source(source, signature)
        return source, None
    expected = check_source(source, signature)
    staged, count = source, None
    # Even with no page selection or open password, copying may be restricted.
    # For authorized encrypted files use the same private staging path as a
    # page selection. Do not send the password to the CLI.
    with open_document(source, password, require_copy=True) as document:
        if spec or password or document.metadata.get('encryption'):
            folder = Path(staging) / 'ppx-source'
            folder.mkdir()
            staged = folder / source.name
            count = _write_selection(document, staged, spec)
    check_source(source, expected)
    return staged, count


def export_office_pdf(command, source, output_dir, mode, spec, signature):
    expected = check_source(source, signature)
    with tempfile.TemporaryDirectory(prefix='ppx-office-') as staging:
        rendered = render_office_pdf(command, source, Path(staging), mode)
        check_source(source, expected)
        with open_document(rendered) as document:
            entry = {'engine': 'LibreOffice', 'sourcePages': document.page_count,
                     'selectedPages': document.page_count, 'officePdfMode': mode}

        def write(target):
            if spec:
                entry['selectedPages'] = select_pdf_pages(rendered, target, spec)
            else:
                shutil.copyfile(rendered, target)
            check_source(source, expected)

        path = write_output(output_dir / rendered.name, write)
    return {'outputs': [{**entry, 'path': str(path), 'fileName': path.name}]}


def export_pdf_word(source, output_dir, mode, spec, signature, password=None, *, ocr_force=False):
    # Reuse the local PDF tool's writer so only the final DOCX is published.
    from api.core.pdf_extract import export_word
    result = export_word(source, {
        'outputDir': str(output_dir), 'pdfWordMode': mode, 'sourceSignature': signature, 'pageSpec': spec,
        'password': password, 'pdfOcrForce': ocr_force,
    })
    path = Path(result['output'])
    return {'outputs': [{
        'path': str(path), 'fileName': path.name, 'engine': 'PPX', 'pdfWordMode': mode,
        **{key: result[key] for key in ('selectedPages', 'emptyPages', 'tableCount', 'imageCount',
                                        'imagePages', 'reusedPages', 'ocrPages', 'lowConfidencePages', 'ocrEmptyPages',
                                        'ocrFailedPages', 'pdfOcrForce', 'warnings') if key in result},
    }]}
