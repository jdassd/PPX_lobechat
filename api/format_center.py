#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Local document converters and FlyingMouse integration for the conversion center."""
from __future__ import annotations

import json
import os
import platform
import shutil
import subprocess
from pathlib import Path
from typing import Any, Dict, Iterable, List

from api.core.context import checkpoint, current_context, iter_progress, operation_directory, record_inputs, run_process
from api.core.conversion_inputs import (
    FORMAT_PATTERN as _FORMAT_PATTERN,
)
from api.core.conversion_inputs import (
    conversion_targets as _conversion_targets,
)
from api.core.conversion_inputs import (
    format_token,
)
from api.core.conversion_inputs import (
    input_files as _input_files,
)
from api.core.conversion_pages import (
    OFFICE_SOURCES,
    PDF_NATIVE_TARGETS,
    export_office_pdf,
    missing_office_components,
    native_pdf_conversion,
    page_options,
    prepare_engine_input,
    select_pdf_pages,
)
from api.core.conversion_warnings import conversion_review, conversion_review_message, conversion_warnings
from api.core.image_conversion import convert_image, is_static_conversion, native_image_targets
from api.core.markdown_assets import publish_markdown
from api.core.ocr_runtime import local_ocr_status
from api.core.office_pdf import FILTERS as OFFICE_FILTERS
from api.core.office_pdf import OfficePreview, office_pdf_inputs
from api.core.office_runtime import find_libreoffice, flyingmouse_environment
from api.core.outputs import output_asset, write_output
from api.core.pdf_render import check_source
from api.utils.error_handler import api_error, api_success
from pyapp.config.config import Config

ENGINE_NAME = 'FlyingMouse Format'
ENGINE_AUTHOR = '牢蜂（LaoFeng）'
ENGINE_LICENSE = '个人非商用许可'
_CONVERSION_TIMEOUT = 6 * 60 * 60
_QUERY_TIMEOUT = 90


class FlyingMouseRuntimeError(RuntimeError):
    """An actionable error returned by the FlyingMouse CLI."""

    def __init__(self, message: str, error_code: str = ''):
        super().__init__(message)
        self.error_code = error_code


def _path_from_env(name: str) -> Path | None:
    raw = str(os.getenv(name) or '').strip().strip('"')
    return Path(raw).expanduser() if raw else None


def _source_roots() -> Iterable[Path]:
    code_root = Path(Config.codeDir).resolve()
    project_root = Path(__file__).resolve().parents[1]
    for candidate in (
        code_root / 'vendor' / 'flyingmouse-format',
        code_root / 'flyingmouse-format',
    ):
        yield candidate

    configured = _path_from_env('PPX_FLYINGMOUSE_ROOT') or _path_from_env('FLYINGMOUSE_FORMAT_ROOT')
    if configured:
        yield configured

    for candidate in (
        code_root.parent / 'flyingmouse-format',
        project_root.parent / 'flyingmouse-format',
    ):
        yield candidate


def _bundled_node() -> Path | None:
    code_root = Path(Config.codeDir).resolve()
    executable_name = 'node.exe' if platform.system() == 'Windows' else 'node'
    for candidate in (
        code_root / 'vendor' / 'flyingmouse-runtime' / executable_name,
        code_root / 'flyingmouse-runtime' / executable_name,
    ):
        if candidate.is_file():
            return candidate
    return None


def _installed_executables() -> Iterable[Path]:
    configured = _path_from_env('PPX_FLYINGMOUSE_EXECUTABLE') or _path_from_env('FLYINGMOUSE_FORMAT_EXECUTABLE')
    if configured:
        yield configured

    system = platform.system()
    if system == 'Windows':
        local_app_data_raw = str(os.getenv('LOCALAPPDATA') or '').strip()
        if local_app_data_raw:
            local_app_data = Path(local_app_data_raw)
            yield local_app_data / 'Programs' / 'FlyingMouse Format' / 'FlyingMouse Format.exe'
            yield local_app_data / 'Programs' / 'flyingmouse-format' / 'FlyingMouse Format.exe'
    elif system == 'Darwin':
        yield Path('/Applications/FlyingMouse Format.app/Contents/MacOS/FlyingMouse Format')
        yield Path.home() / 'Applications' / 'FlyingMouse Format.app' / 'Contents' / 'MacOS' / 'FlyingMouse Format'


def _public_runtime(runtime: Dict[str, Any]) -> Dict[str, Any]:
    return {
        'available': bool(runtime.get('available')),
        'mode': runtime.get('mode') or '',
        'path': runtime.get('path') or '',
        'detail': runtime.get('detail') or '',
    }


def discover_flyingmouse_runtime() -> Dict[str, Any]:
    """Find a source checkout or installed FlyingMouse CLI without executing it."""
    checked: List[str] = []
    configured_node = _path_from_env('PPX_FLYINGMOUSE_NODE_PATH') or _path_from_env('FLYINGMOUSE_NODE_PATH')
    bundled_node = _bundled_node()
    if configured_node and configured_node.is_file():
        node_command = str(configured_node)
    elif bundled_node:
        node_command = str(bundled_node)
    else:
        node_command = shutil.which('node')

    explicit_cli = _path_from_env('PPX_FLYINGMOUSE_CLI_PATH') or _path_from_env('FLYINGMOUSE_FORMAT_CLI_PATH')
    source_candidates = [explicit_cli] if explicit_cli else []
    source_candidates.extend(root / 'cli.js' for root in _source_roots())
    seen = set()
    for cli_path in source_candidates:
        if not cli_path:
            continue
        cli_path = cli_path.resolve()
        identity = os.path.normcase(str(cli_path))
        if identity in seen:
            continue
        seen.add(identity)
        checked.append(str(cli_path))
        if not cli_path.is_file():
            continue
        if not node_command:
            continue
        bundled_root = (Path(Config.codeDir).resolve() / 'vendor' / 'flyingmouse-format').resolve()
        is_bundled = cli_path == bundled_root / 'cli.js'
        return {
            'available': True,
            'mode': 'bundled' if is_bundled else 'source',
            'path': str(cli_path),
            'cwd': str(cli_path.parent),
            'command': [node_command, str(cli_path)],
            'detail': 'PPX 内置 FlyingMouse Format 已就绪' if is_bundled else f'已连接源码运行时：{cli_path.parent}',
        }

    for executable in _installed_executables():
        executable = executable.expanduser().resolve()
        checked.append(str(executable))
        if not executable.is_file():
            continue
        return {
            'available': True,
            'mode': 'installed',
            'path': str(executable),
            'cwd': str(executable.parent),
            'command': [str(executable), '--cli'],
            'detail': f'已连接安装版：{executable}',
        }

    bundled_cli = Path(Config.codeDir).resolve() / 'vendor' / 'flyingmouse-format' / 'cli.js'
    if bundled_cli.is_file() and not node_command:
        detail = 'PPX 内置 FlyingMouse 源码存在，但内置 Node 运行时缺失；请重新安装完整版本。'
    elif any(Path(item).is_file() and Path(item).suffix.lower() == '.js' for item in checked) and not node_command:
        detail = '已找到 FlyingMouse 源码，但未检测到 Node.js 18+；开发环境请运行 pnpm run prepare:flyingmouse。'
    else:
        detail = '未检测到内置 FlyingMouse Format；请重新安装完整版本。开发环境可运行 pnpm run prepare:flyingmouse。'
    return {
        'available': False,
        'mode': '',
        'path': '',
        'cwd': '',
        'command': [],
        'detail': detail,
        'checked': checked[:8],
    }


def _json_line(text: str) -> Dict[str, Any] | None:
    for line in reversed(str(text or '').splitlines()):
        candidate = line.strip()
        if not candidate:
            continue
        try:
            value = json.loads(candidate)
        except (TypeError, ValueError):
            continue
        if isinstance(value, dict):
            return value
    return None


def _creation_flags() -> int:
    if platform.system() != 'Windows':
        return 0
    flags = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
    flags |= getattr(subprocess, 'CREATE_NEW_PROCESS_GROUP', 0)
    return flags


def _run_cli(runtime: Dict[str, Any], arguments: List[str], timeout: int, *, staging=None) -> Dict[str, Any]:
    if not runtime.get('available'):
        raise FlyingMouseRuntimeError(runtime.get('detail') or 'FlyingMouse Format 未就绪', 'ENGINE_UNAVAILABLE')

    command = [*runtime['command'], *arguments]
    if '--json' not in command:
        command.append('--json')

    environment = flyingmouse_environment(os.environ, runtime)
    if staging is not None:
        # The public CLI only downloads the primary file. Its per-job working
        # directory also holds the original document's Markdown image files.
        runtime_dir = Path(staging) / '.engine'
        runtime_dir.mkdir(mode=0o700)
        environment['FLYINGMOUSE_RUNTIME_DIR'] = str(runtime_dir.resolve())
    else:
        runtime_dir = Path(Config.appDataDir or Config.staticDir) / 'flyingmouse-runtime'
        runtime_dir.mkdir(parents=True, exist_ok=True)
        environment.setdefault('FLYINGMOUSE_RUNTIME_DIR', str(runtime_dir))

    try:
        process = run_process(
            command,
            cwd=runtime.get('cwd') or None,
            capture_output=True,
            text=True,
            encoding='utf-8',
            errors='replace',
            env=environment,
            creationflags=_creation_flags(),
            start_new_session=platform.system() != 'Windows',
            timeout=timeout,
        )
        stdout, stderr = process.stdout, process.stderr
    except subprocess.TimeoutExpired as exc:
        raise FlyingMouseRuntimeError('转换引擎执行超时，请减少单次文件数量后重试', 'ENGINE_TIMEOUT') from exc
    except OSError as exc:
        raise FlyingMouseRuntimeError(f'无法启动 FlyingMouse Format：{exc}', 'ENGINE_START_FAILED') from exc

    output = _json_line(stdout)
    error_output = _json_line(stderr)
    if process.returncode != 0:
        payload = error_output or output or {}
        message = str(payload.get('error') or '').strip()
        if not message:
            message = next((line.strip() for line in reversed(stderr.splitlines()) if line.strip()), '')
        raise FlyingMouseRuntimeError(
            message or f'FlyingMouse Format 执行失败（退出码 {process.returncode}）',
            str(payload.get('errorCode') or 'ENGINE_FAILED'),
        )
    if not output:
        raise FlyingMouseRuntimeError('FlyingMouse Format 未返回可解析的 JSON 结果', 'ENGINE_INVALID_RESPONSE')
    if output.get('ok') is False:
        raise FlyingMouseRuntimeError(
            str(output.get('error') or '转换失败'),
            str(output.get('errorCode') or 'CONVERSION_FAILED'),
        )
    return output


def _options_dict(options: Dict[str, Any] | None) -> Dict[str, Any]:
    if options is None:
        return {}
    if not isinstance(options, dict):
        raise ValueError('参数格式错误')
    return options


def _target_format(options: Dict[str, Any]) -> str:
    value = format_token(options.get('targetFormat'))
    if not value or not _FORMAT_PATTERN.fullmatch(value):
        raise ValueError('请选择有效的目标格式')
    return value


def _output_directory(options: Dict[str, Any]) -> Path:
    raw = str(options.get('outputDir') or '').strip()
    target = Path(raw).expanduser() if raw else Path(Config.downloadDir or Path.home() / 'Downloads') / 'PPX转换结果'
    target = target.resolve()
    target.mkdir(parents=True, exist_ok=True)
    if not target.is_dir():
        raise ValueError('输出位置不是有效目录')
    return target


def _pdf_output_path(options: Dict[str, Any], output_dir: Path) -> Path | None:
    raw_name = str(options.get('outputName') or '').strip()
    if not raw_name:
        return None
    name = Path(raw_name).name
    if name != raw_name or name in {'.', '..'}:
        raise ValueError('输出文件名无效')
    if not name.lower().endswith('.pdf'):
        name += '.pdf'
    return output_dir / name


def _conversion_payload(result: Dict[str, Any], output_dir: Path, message: str) -> Dict[str, Any]:
    outputs = result.get('outputs') if isinstance(result.get('outputs'), list) else []
    files = [str(item.get('path')) for item in outputs if isinstance(item, dict) and item.get('path')]
    return api_success(
        message,
        files=files,
        outputs=outputs,
        outputDir=str(output_dir),
        warnings=conversion_warnings(outputs),
        engine={'name': ENGINE_NAME, 'author': ENGINE_AUTHOR, 'license': ENGINE_LICENSE},
    )


def _commit_engine_outputs(result, staging, output_dir, *, output_spec='', input_pages=None):
    root = Path(staging).resolve()
    prepared = []
    for item in result.get('outputs') or []:
        source = (root / item['path']).resolve()
        relative = source.relative_to(root)
        if not relative.parts or relative.parts[0] == '.engine' or not source.is_file() or not source.stat().st_size:
            raise ValueError('转换引擎没有生成有效输出文件')
        destination = Path(output_dir) / relative
        destination.resolve().relative_to(Path(output_dir).resolve())
        prepared.append((item, source, destination))
    if not prepared:
        raise ValueError('转换引擎未提供任何输出文件')
    if output_spec and (len(prepared) != 1 or prepared[0][1].suffix.lower() != '.pdf'):
        raise ValueError('目标文件不是单份 PDF，无法按要求选页')
    outputs = []
    for item, source, destination in prepared:
        entry = {**item, 'engine': ENGINE_NAME}
        if output_spec:
            def save_pages(path):
                entry['selectedPages'] = select_pdf_pages(source, path, output_spec)
            final = write_output(destination, save_pages)
        else:
            if input_pages is not None:
                entry['selectedPages'] = input_pages
            final = publish_markdown(source, destination, root, entry) if source.suffix.lower() == '.md' else None
            if final is None:
                final = write_output(destination, lambda target: shutil.copy2(source, target))
        if entry.get('warnings'):
            # Retain the CLI's structured diagnostics and expose the same
            # localized text in individual rows and in the batch summary.
            entry['warningMessages'] = conversion_warnings([entry])
        outputs.append({**entry, 'path': str(final), 'fileName': final.name})
    return {**result, 'outputs': outputs}


def _office_runtime(runtime):
    command = find_libreoffice(runtime)
    inputs = office_pdf_inputs(command)
    return {
        'officeCommand': command, 'officePdfInputs': inputs,
        'missingOfficeComponents': missing_office_components(runtime, command, inputs),
    }


def _standard_office_types(options):
    """Keep the exceptions shown before export stable on replay."""
    formats = options.get('officePdfStandardTypes') or []
    if not isinstance(formats, list) or any(not isinstance(item, str) for item in formats):
        raise ValueError('采用标准质量的 Office 格式必须是扩展名列表')
    selected = {item.strip().lower().lstrip('.') for item in formats if item.strip()}
    if not selected <= OFFICE_SOURCES:
        raise ValueError('请检查采用标准质量的 Office 扩展名，每行填写一种格式')
    return selected


def _convert_one(runtime, source, target, options, page_choices, output_dir):
    spec, signature, password = page_options(source, target, options, page_choices)
    extension = source.suffix.lower().lstrip('.')
    missing = runtime.get('missingOfficeComponents', {}).get(extension)
    if target == 'pdf' and missing:
        raise ValueError(f'{extension.upper()} 转 PDF 需要补装 LibreOffice {missing} 组件')
    if target == 'pdf' and extension in OFFICE_FILTERS:
        office = runtime.get('officeCommand') or ''
        mode = 'auto' if extension in runtime.get('officePdfStandardTypes', ()) else options.get('officePdfMode') or 'auto'
        if office and extension in runtime.get('officePdfInputs', OFFICE_FILTERS):
            return export_office_pdf(office, source, output_dir, mode, spec, signature)
        if signature or mode != 'auto':
            raise ValueError('当前排版或导出质量需要对应的 LibreOffice 组件，请确认后重新读取')
    is_pdf = source.suffix.lower() == '.pdf'
    if is_pdf:
        if target == 'xlsx' and options.get('pdfExcelMode') == 'ocr':
            status = runtime.get('tableOcr') or local_ocr_status()
            if not status.get('available'):
                raise ValueError('扫描表格需要本机 OCR。' + (status.get('detail') or '请检查应用组件'))
        result = native_pdf_conversion(source, output_dir, target, options, spec, signature, password,
                                       runtime.get('available'))
        if result is not None:
            return result
    static_image = is_static_conversion(extension, target)
    if static_image:
        mode = options.get('staticImageMode') or 'auto'
        if mode not in ('auto', 'native'):
            raise ValueError('请选择有效的静态图片转换方式')
        if mode == 'native':
            return convert_image(source, output_dir, target, options=options)
        if not runtime.get('available') or (extension, target) in runtime.get('nativeImagePairs', ()):
            return convert_image(source, output_dir, target)
    if not runtime.get('available'):
        raise FlyingMouseRuntimeError(runtime.get('detail') or '转换引擎未就绪', 'ENGINE_UNAVAILABLE')
    with operation_directory(prefix='.ppx-convert-', dir=output_dir) as staging:
        input_path, count = prepare_engine_input(source, staging, spec, signature, password, target=target)
        arguments = ['convert', str(input_path), '--to', target, '--output-dir', staging]
        compression_level = str(options.get('compressionLevel', ''))
        if target == 'zip' and compression_level in set('0123456789'):
            arguments.extend(['--compression-level', compression_level])
        video_codec = str(options.get('videoCodec') or '').lower()
        if target in {'mp4', 'mov', 'mkv'} and video_codec in {'h264', 'h265', 'av1'}:
            arguments.extend(['--video-codec', video_codec])
        try:
            result = _run_cli(runtime, arguments, _CONVERSION_TIMEOUT, staging=staging)
        except FlyingMouseRuntimeError as exc:
            # Only fall back on missing capabilities. A failed decode may be
            # an animation or a damaged document and must not lose content.
            unsupported = exc.error_code in {'UNSUPPORTED_TARGET', 'TARGET_UNAVAILABLE_FOR_SOURCE'}
            if not static_image or not (unsupported or exc.error_code in {
                'ENGINE_UNAVAILABLE', 'ENGINE_START_FAILED', 'ENGINE_INVALID_RESPONSE'
            }):
                raise
            checkpoint()
            if unsupported:
                # One CLI rejection per pair, even for large mixed batches.
                runtime.setdefault('nativeImagePairs', set()).add((extension, target))
                return convert_image(source, output_dir, target)
            result = convert_image(source, output_dir, target)
            result['outputs'][0].setdefault('warnings', []).append('外部引擎未就绪，已使用 PPX 转换静态图片。')
            return result
        if signature:
            check_source(source, signature)
        return _commit_engine_outputs(result, staging, output_dir,
                                      output_spec=spec if not is_pdf else '', input_pages=count)


class FormatCenterMixin:
    """Report the targets this machine can actually use."""

    _office_pages = OfficePreview()

    def format_center_office_preview(self, options=None):
        try:
            opts = _options_dict(options)
            if opts.get('release'):
                self._office_pages.release(opts.get('previewSession'))
                return api_success()
            command = find_libreoffice(discover_flyingmouse_runtime())
            return api_success(**self._office_pages.read(command, opts))
        except Exception as exc:
            return api_error(f'读取文档排版失败：{exc}')

    def format_center_capabilities(self):
        runtime = discover_flyingmouse_runtime()
        office = _office_runtime(runtime)
        local = {
            'nativePdfWord': True, 'pdfTargets': list(PDF_NATIVE_TARGETS), 'localOcr': local_ocr_status(),
            'officePdfInputs': office['officePdfInputs'], 'missingOfficeComponents': office['missingOfficeComponents'],
            'nativeImages': native_image_targets(),
            'runtime': _public_runtime(runtime),
            'engine': {'name': ENGINE_NAME, 'author': ENGINE_AUTHOR, 'license': ENGINE_LICENSE},
        }
        if not runtime.get('available'):
            return api_success('转换引擎未就绪', available=False, detail=runtime.get('detail'), **local)
        try:
            capabilities = _run_cli(runtime, ['capabilities'], _QUERY_TIMEOUT)
            return api_success(
                '转换引擎已就绪', available=True, detail=runtime.get('detail'),
                capabilities=capabilities, groups=capabilities.get('groups') or {},
                optional=capabilities.get('optional') or [], **local,
            )
        except FlyingMouseRuntimeError as exc:
            return api_success('已找到转换引擎，但能力检测失败', available=False,
                               detail=str(exc), errorCode=exc.error_code, **local)

    def format_center_targets(self, options: Dict[str, Any] | None = None):
        try:
            opts = _options_dict(options)
            raw_inputs = opts.get('files') or opts.get('extensions') or []
            if isinstance(raw_inputs, (str, os.PathLike)):
                raw_inputs = [raw_inputs]
            if not isinstance(raw_inputs, list) or not raw_inputs:
                return api_error('请先选择要转换的文件')
            if len(raw_inputs) > 10000:
                return api_error('单次最多分析 10000 个文件，请分批转换')

            extensions = {}
            for item in raw_inputs:
                raw = item.get('path') if isinstance(item, dict) else item
                value = str(raw or '').strip()
                suffix = Path(value).suffix.lower().lstrip('.')
                extension = suffix or ('' if opts.get('files') else value.lower().lstrip('.'))
                extensions[extension] = None
                if len(extensions) > 200:
                    return api_error('单次最多分析 200 种源格式，请按格式分批处理')
            extensions = list(extensions)

            runtime = discover_flyingmouse_runtime()
            office = _office_runtime(runtime) if any(ext in OFFICE_SOURCES for ext in extensions) else {}
            office_inputs = office.get('officePdfInputs', ())
            image_targets = native_image_targets()
            unavailable = '' if runtime.get('available') else runtime.get('detail') or '需要 FlyingMouse 转换引擎'
            items = []
            for extension in extensions:
                checkpoint()
                if not _FORMAT_PATTERN.fullmatch(extension):
                    items.append({'extension': extension, 'targets': [], 'error': '无法识别文件扩展名'})
                    continue
                if unavailable:
                    item = {'targets': [], 'error': unavailable}
                else:
                    try:
                        item = _run_cli(runtime, ['targets', extension], _QUERY_TIMEOUT)
                    except FlyingMouseRuntimeError as exc:
                        if exc.error_code in {'ENGINE_UNAVAILABLE', 'ENGINE_START_FAILED', 'ENGINE_TIMEOUT', 'ENGINE_INVALID_RESPONSE'}:
                            unavailable = str(exc) or '转换引擎没有响应'
                        item = {'targets': [], 'error': str(exc), 'errorCode': exc.error_code}
                available = list(item.get('targets') or [])
                if extension == 'pdf':
                    item = {**item, 'engineTargets': list(available), 'nativeDocxOnly': 'docx' not in available}
                    available.extend(target for target in PDF_NATIVE_TARGETS if target not in available)
                missing = office.get('missingOfficeComponents', {}).get(extension)
                if missing:
                    available = [fmt for fmt in available if fmt != 'pdf']
                    reason = f'{extension.upper()} 转 PDF 需要补装 LibreOffice {missing} 组件'
                    item = {**item, 'officeIssue': reason, 'error': reason}
                elif extension in office_inputs and 'pdf' not in available:
                    available.append('pdf')
                if extension in image_targets:
                    item = {**item, 'engineTargets': list(available)}
                    available.extend(fmt for fmt in image_targets[extension] if fmt not in available)
                items.append({**item, 'extension': extension, 'targets': available,
                              'error': '' if available else item.get('error') or '当前引擎没有可用的目标格式'})
            common_targets = list(items[0]['targets'])
            for item in items[1:]:
                allowed = set(item['targets'])
                common_targets = [target for target in common_targets if target in allowed]
            return api_success(
                '已分析可用目标格式',
                items=items,
                extensions=extensions,
                commonTargets=common_targets,
                mixed=len(extensions) > 1,
            )
        except FlyingMouseRuntimeError as exc:
            return api_error(str(exc), errorCode=exc.error_code)
        except Exception as exc:
            return api_error(f'分析格式失败：{exc}')

    def format_center_convert(self, options: Dict[str, Any] | None = None):
        try:
            opts = _options_dict(options)
            page_choices = {}
            files = _input_files(opts, check_exists=False, page_choices=page_choices)
            by_path, by_extension = _conversion_targets(opts.get('targets') or {}, pinned=opts.get('_resolvedFilesOnly') is True)
            output_dir = _output_directory(opts)
            runtime = discover_flyingmouse_runtime()
            if opts.get('pdfExcelMode') == 'ocr':
                runtime = {**runtime, 'tableOcr': local_ocr_status()}
            if any(file.suffix.lower().lstrip('.') in OFFICE_SOURCES for file in files):
                runtime = {**runtime, **_office_runtime(runtime),
                           'officePdfStandardTypes': _standard_office_types(opts)}
            record_inputs(files)
            # FlyingMouse 的桌面界面允许批量中的单项失败后继续。CLI 的多文件模式会在
            # 首个错误处退出，因此适配层逐项调用并汇总，保留已经成功的输出。
            outputs = []
            failures = []
            item_results = []
            for source in iter_progress(files, '正在转换'):
                extension = source.suffix.lower().lstrip('.')
                selected = by_path.get(os.path.normcase(str(source)), by_extension.get(extension, opts.get('targetFormat')))
                try:
                    if opts.get('_resolvedFilesOnly') is True and source.resolve() != source:
                        raise ValueError('排队后源文件的实际路径已变化，请重新选择文件')
                    if not source.is_file():
                        raise FileNotFoundError(f'源文件不存在：{source}')
                    target = _target_format({'targetFormat': selected})
                    result = _convert_one(runtime, source, target, opts, page_choices, output_dir)
                    converted = [{**entry, 'input': str(source), 'targetFormat': target}
                                 for entry in result['outputs']]
                    outputs.extend(converted)
                    assets = [output_asset(x['path']) for x in converted]
                    for asset, entry in zip(assets, converted, strict=False):
                        if entry.get('markdownImageSignature'):
                            asset['markdownImageSignature'] = entry['markdownImageSignature']
                    delivered = Path(converted[0]['path']).suffix.lower().lstrip('.')
                    message = f'已转换为 {target.upper()}'
                    if delivered and delivered != target:
                        message = f'已生成 {delivered.upper()}（{target.upper()}）'
                    if converted[0].get('selectedPages'):
                        message += f'，共 {converted[0]["selectedPages"]} 页'
                    if converted[0].get('markdownImages'):
                        message += f'，同目录已保存 {converted[0]["markdownImages"]} 张配图'
                    if converted[0].get('markdownReview'):
                        message += '，请核对外置图片'
                    if converted[0].get('pdfExcelMode'):
                        message += f'，提取 {converted[0].get("tableCount", 0)} 个表格'
                    if converted[0].get('width') and converted[0].get('height'):
                        message += f'，{converted[0]["width"]} × {converted[0]["height"]} 像素'
                    if converted[0].get('imageEncoding'):
                        message += f'，PPX {converted[0]["imageEncoding"]}'
                    if converted[0].get('reusedPages'):
                        message += f'，{len(converted[0]["reusedPages"])} 页沿用原文字层'
                    if converted[0].get('markedCells'):
                        message += f'，{converted[0]["markedCells"]} 格需核对'
                    elif converted[0].get('lowConfidencePages'):
                        message += f'，{len(converted[0]["lowConfidencePages"])} 页含待核对文字'
                    if converted[0].get('noTablePages'):
                        message += f'，{len(converted[0]["noTablePages"])} 页未找到表格'
                    if converted[0].get('ocrFailedPages'):
                        message += f'，{len(converted[0]["ocrFailedPages"])} 页识别失败'
                        message += '，请查看提取记录' if converted[0].get('pdfExcelMode') else '，已保留整页图片'
                    item = {'input': str(source), 'targetFormat': target, 'status': 'success',
                            'engine': converted[0].get('engine') or ENGINE_NAME,
                            'message': message, 'outputs': assets, 'outputAssets': assets}
                    # Interrupted batches may only have per-file receipts.
                    # Preserve the review details alongside, not as extra files.
                    if delivered == 'md' or any(entry.get('warnings') for entry in converted) or any(
                            key in converted[0] for key in ('pdfWordMode', 'pdfExcelMode', 'imageEncoding', 'selectedPages')):
                        item['outputDetails'] = converted
                except Exception as exc:
                    checkpoint()
                    failure = {'input': str(source), 'targetFormat': selected, 'error': str(exc),
                               'errorCode': getattr(exc, 'error_code', 'CONVERSION_FAILED')}
                    failures.append(failure)
                    item = {**failure, 'status': 'failed', 'message': str(exc), 'outputs': [], 'outputAssets': []}
                item_results.append(item)
                context = current_context()
                if context:
                    context.emit(itemResult=item)

            if not outputs:
                first_error = failures[0]['error'] if failures else '转换引擎没有生成输出文件'
                return api_error(first_error, errorCode=failures[0]['errorCode'] if failures else 'CONVERSION_FAILED',
                                 failures=failures, itemResults=item_results, outputDir=str(output_dir))

            failed = len(failures)
            succeeded = len(files) - failed
            message = f'已转换 {succeeded} 个文件' if not failed else f'已转换 {succeeded} 个文件，{failed} 个失败'
            review = conversion_review(outputs)
            message += conversion_review_message(review)
            response = _conversion_payload({'outputs': outputs}, output_dir, message)
            if any(entry.get('markdownImageSignature') for entry in outputs):
                # Keep image signatures on the primary assets as well as the
                # per-input receipts when generic result enrichment runs.
                response['outputAssets'] = [asset for item in item_results for asset in item['outputs']]
            response['engines'] = list(dict.fromkeys(item.get('engine') or ENGINE_NAME for item in outputs))
            if response['engines'] != [ENGINE_NAME]:
                response['engine'] = {'name': '、'.join(response['engines'])}
            response.update({'failures': failures, 'partial': bool(failures), 'itemResults': item_results,
                             **review, 'succeeded': succeeded, 'failed': failed})
            return response
        except FlyingMouseRuntimeError as exc:
            return api_error(str(exc), errorCode=exc.error_code)
        except Exception as exc:
            return api_error(f'转换失败：{exc}')

    def format_center_images_to_pdf(self, options: Dict[str, Any] | None = None):
        try:
            opts = _options_dict(options)
            files = _input_files(opts)
            output_dir = _output_directory(opts)
            runtime = discover_flyingmouse_runtime()
            with operation_directory(prefix='.ppx-convert-', dir=output_dir) as staging:
                output_path = _pdf_output_path(opts, Path(staging))
                arguments = ['images-to-pdf', *(str(path) for path in files)]
                arguments.extend(['--output', str(output_path)] if output_path else ['--output-dir', staging])
                result = _run_cli(runtime, arguments, _CONVERSION_TIMEOUT, staging=staging)
                result = _commit_engine_outputs(result, staging, output_dir)
            return _conversion_payload(result, output_dir, f'已将 {len(files)} 张图片合成为 PDF')
        except FlyingMouseRuntimeError as exc:
            return api_error(str(exc), errorCode=exc.error_code)
        except Exception as exc:
            return api_error(f'图片合成 PDF 失败：{exc}')

    def format_center_merge_pdfs(self, options: Dict[str, Any] | None = None):
        try:
            opts = _options_dict(options)
            files = _input_files(opts, minimum=2)
            if any(path.suffix.lower() != '.pdf' for path in files):
                return api_error('PDF 合并只支持 PDF 文件')
            output_dir = _output_directory(opts)
            runtime = discover_flyingmouse_runtime()
            with operation_directory(prefix='.ppx-convert-', dir=output_dir) as staging:
                output_path = _pdf_output_path(opts, Path(staging))
                arguments = ['merge-pdfs', *(str(path) for path in files)]
                arguments.extend(['--output', str(output_path)] if output_path else ['--output-dir', staging])
                result = _run_cli(runtime, arguments, _CONVERSION_TIMEOUT, staging=staging)
                result = _commit_engine_outputs(result, staging, output_dir)
            return _conversion_payload(result, output_dir, f'已合并 {len(files)} 个 PDF')
        except FlyingMouseRuntimeError as exc:
            return api_error(str(exc), errorCode=exc.error_code)
        except Exception as exc:
            return api_error(f'合并 PDF 失败：{exc}')
