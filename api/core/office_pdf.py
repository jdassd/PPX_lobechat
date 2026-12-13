"""Headless Office pagination shared by Word, the thumbnail picker and PDF export."""
from __future__ import annotations

import json
import re
import subprocess
import tempfile
import threading
from pathlib import Path

from api.core.context import checkpoint, run_process
from api.core.office_ooxml import inspect_package
from api.core.office_runtime import office_components, office_console_command
from api.core.pdf_access import open_pdf
from api.core.pdf_render import check_source, page_thumbnail

FILTERS = {
    **dict.fromkeys(('doc', 'docx', 'odt', 'rtf'), 'writer_pdf_Export'),
    **dict.fromkeys(('xls', 'xlsx', 'xlsm', 'ods'), 'calc_pdf_Export'),
    **dict.fromkeys(('ppt', 'pptx', 'odp'), 'impress_pdf_Export'),
}
MODES = ('auto', 'screen', 'print')


def office_pdf_inputs(command: str) -> list[str]:
    components = office_components(command)
    return [ext for ext, name in FILTERS.items() if components[name.split('_', 1)[0]] is not False]


def _quality_launcher(command: str, flags: list[str]) -> str:
    # Through 7.3 the PDF filter silently ignores JSON options, even on success.
    launcher = office_console_command(command)
    hint = '请改用默认质量，或使用 LibreOffice 7.4 及以上版本的命令行程序'
    if not launcher:
        raise RuntimeError(f'无法找到 soffice.com，不能确认 PDF 输出质量。{hint}')
    try:
        result = run_process([launcher, *flags, '--version'], check=True, text=False, timeout=10)
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError(f'读取 LibreOffice 版本超时。{hint}') from exc
    except (OSError, subprocess.CalledProcessError) as exc:
        raise RuntimeError(f'无法读取 LibreOffice 版本。{hint}') from exc
    version = re.search(
        rb'\bLibreOffice(?:Dev)?(?:\s+Community)?\s+(\d{1,4})\.(\d{1,3})(?!\d)',
        result.stdout.replace(b'\x00', b''), re.IGNORECASE,
    )
    if not version:
        raise RuntimeError(f'无法确认 LibreOffice 版本。{hint}')
    major, minor = map(int, version.groups())
    if (major, minor) < (7, 4):
        raise RuntimeError(f'LibreOffice {major}.{minor} 不支持指定 PDF 输出质量。{hint}')
    return launcher


def _filter_for(source: Path, mode: str):
    if mode not in MODES:
        raise ValueError('请选择有效的 PDF 输出质量')
    if mode == 'auto':
        return 'pdf'
    name = FILTERS.get(source.suffix.lower().lstrip('.'))
    if not name:
        raise ValueError('该格式不支持指定 PDF 输出质量')
    if mode == 'screen':
        values = {
            'UseLosslessCompression': False, 'Quality': 75,
            'ReduceImageResolution': True, 'MaxImageResolution': 150,
        }
    else:
        values = {'UseLosslessCompression': True, 'ReduceImageResolution': False}
    parameters = {
        key: {'type': 'boolean' if isinstance(value, bool) else 'long', 'value': str(value).lower()}
        for key, value in values.items()
    }
    return 'pdf:' + name + ':' + json.dumps(parameters, separators=(',', ':'))


def _convert(command, flags, source, out_dir, export_filter) -> Path:
    extension = export_filter.split(':', 1)[0]
    target = out_dir / f'{source.stem}.{extension}'
    if target.exists() or target.is_symlink():
        raise RuntimeError('临时排版目录中已存在同名文件，已停止以免覆盖')
    cmd = [command, *flags, '--convert-to', export_filter, '--outdir', str(out_dir), str(source.absolute())]
    try:
        run_process(cmd, check=True, capture_output=True, text=False, timeout=180)
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError('LibreOffice 转换超时') from exc
    except subprocess.CalledProcessError as exc:
        detail = (exc.stderr or b'').decode('utf-8', 'ignore').strip()
        raise RuntimeError(f'LibreOffice 转换失败：{detail or exc.returncode}') from exc
    checkpoint()
    if target.is_symlink() or not target.is_file() or not target.stat().st_size:
        raise RuntimeError(f'LibreOffice 未生成 {extension.upper()}，请检查文档格式、打开密码和文件是否完整')
    return target


def render_office_pdf(command: str, source: Path, out_dir: Path, mode: str = 'auto') -> Path:
    """The caller owns a private temporary output directory, never a user folder."""
    if not command:
        raise RuntimeError('此操作需要本机 LibreOffice，请检查转换引擎与说明')
    extension = source.suffix.lower().lstrip('.')
    if extension in FILTERS and extension not in office_pdf_inputs(command):
        part = FILTERS[extension].split('_', 1)[0]
        raise RuntimeError(f'请补装 LibreOffice {part.title()} 组件后再处理 {extension.upper()} 文件')
    export_filter = _filter_for(source, mode)
    version = check_source(source, None)
    document = inspect_package(source)
    out_dir = out_dir.absolute()
    out_dir.mkdir(parents=True, exist_ok=True)
    profile = out_dir / 'lo_profile'
    flags = [
        '--headless', '--norestore', '--invisible', '--nologo',
        f'-env:UserInstallation={profile.as_uri()}',
    ]
    if mode != 'auto':
        command = _quality_launcher(command, flags)
    check_source(source, version)
    if document and document.normalize:
        # The marked Word pagination copy can itself live in out_dir. Never
        # export DOCX over that copy or the original, even if names coincide.
        with tempfile.TemporaryDirectory(prefix='normalize-', dir=out_dir) as temporary:
            try:
                normalized = _convert(command, flags, source, Path(temporary), 'docx:MS Word 2007 XML')
                result = inspect_package(normalized)
                if not result or (document.has_text and not result.has_text):
                    raise ValueError('临时文档缺少原有正文。请在 WPS 或 Word 中另存副本后重试')
            except (OSError, RuntimeError) as exc:
                raise RuntimeError(f'DOCX 规范化失败，已停止以免 PDF 缺页。请在 WPS 或 Word 中另存副本后重试。{exc}') from exc
            except ValueError as exc:
                raise ValueError(f'DOCX 规范化失败，已停止以免 PDF 缺页。{exc}') from exc
            check_source(source, version)
            pdf = _convert(command, flags, normalized, out_dir, export_filter)
    else:
        pdf = _convert(command, flags, source, out_dir, export_filter)
    check_source(source, version)
    return pdf


class OfficePreview:
    """Keep at most one small rendered PDF in memory while a page picker is open."""

    def __init__(self):
        self._lock = threading.Lock()
        self._key = None
        self._data = None

    def release(self, session):
        with self._lock:
            if self._key and self._key[0] == session:
                self._data = self._key = None

    def read(self, command, options):
        source = Path(options.get('filePath') or '').expanduser().resolve()
        if source.suffix.lower().lstrip('.') not in FILTERS or not source.is_file():
            raise ValueError('请先选择可排版的 Office 文档')
        session = str(options.get('previewSession') or '')
        mode = str(options.get('officePdfMode') or 'auto')
        offset = max(int(options.get('offset') or 0), 0)
        limit = min(max(int(options.get('limit') or 8), 1), 16)
        signature = check_source(source, options.get('sourceSignature'))
        key = (session, source, signature, command, mode)
        with self._lock, tempfile.TemporaryDirectory(prefix='ppx-pagination-') as temp:
            pdf = None
            if not session or self._key != key or not self._data:
                self._data = self._key = None
                pdf = render_office_pdf(command, source, Path(temp), mode)
                check_source(source, signature)
                if session and pdf.stat().st_size <= 32 * 1024 * 1024:
                    self._data = pdf.read_bytes()
                    self._key = key
            document = open_pdf(stream=self._data, filetype='pdf') if self._data else open_pdf(pdf)
            with document as doc:
                total = doc.page_count
                if not 0 <= offset < total:
                    raise ValueError('此页已超出范围，请重新读取文档')
                pages = [page_thumbnail(doc.load_page(index), 180) for index in range(offset, min(total, offset + limit))]
            check_source(source, signature)
        return {'pages': pages, 'pageCount': total, 'sourceSignature': signature}
