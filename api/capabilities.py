#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Runtime capability discovery exposed to the desktop frontend."""
from __future__ import annotations

import importlib.util
import shutil

from api.core.image_conversion import native_image_targets
from api.core.ocr_runtime import local_ocr_status
from api.core.conversion_pages import missing_office_components
from api.core.office_pdf import office_pdf_inputs
from api.core.office_runtime import find_libreoffice, office_components
from api.core.video_runtime import find_video_program
from api.format_center import discover_flyingmouse_runtime
from api.utils.error_handler import api_success, safe_execute
from pyapp.config.config import Config


class CapabilitiesMixin:
    """Report optional dependencies without importing heavyweight runtimes."""

    @staticmethod
    def _module_available(name: str) -> bool:
        try:
            return importlib.util.find_spec(name) is not None
        except (ImportError, AttributeError, ValueError):
            return False

    @staticmethod
    def _find_libreoffice(runtime=None) -> str:
        return find_libreoffice(runtime or discover_flyingmouse_runtime())

    @safe_execute
    def capabilities_get(self):
        ocr = local_ocr_status()
        ffmpeg_path = find_video_program('ffmpeg', shutil.which) or ''
        ffprobe_path = find_video_program('ffprobe', shutil.which) or ''
        playwright_ready = self._module_available('playwright')
        flyingmouse_runtime = discover_flyingmouse_runtime()
        libreoffice_path = self._find_libreoffice(flyingmouse_runtime)
        components = office_components(libreoffice_path)
        local_office_inputs = office_pdf_inputs(libreoffice_path)
        office_ready = bool(libreoffice_path) and any(ready is not False for ready in components.values())
        office_detail = libreoffice_path or '按页处理 Word 和本地排版预览需要 LibreOffice'
        missing = [name.title() for name, ready in components.items() if ready is False]
        if libreoffice_path and missing:
            office_detail += '，缺少 ' + '、'.join(missing) + ' 组件'
        chromium_ready = False
        if playwright_ready and hasattr(self, '_wa_chromium_installed'):
            try:
                chromium_ready = bool(self._wa_chromium_installed())
            except Exception:
                chromium_ready = False

        capabilities = {
            'ocr': {
                'id': 'ocr',
                'name': '离线 OCR',
                **ocr,
            },
            'ffmpeg': {
                'id': 'ffmpeg',
                'name': '视频工具链',
                'available': bool(ffmpeg_path and ffprobe_path),
                'detail': 'FFmpeg 与 ffprobe 已就绪' if ffmpeg_path and ffprobe_path else '需要安装 FFmpeg 并加入 PATH',
            },
            'libreoffice': {
                'id': 'libreoffice',
                'name': 'Office 排版与 PDF 导出',
                'available': office_ready,
                'partial': office_ready and bool(missing),
                'components': components,
                'officePdfInputs': local_office_inputs,
                'missingOfficeComponents': missing_office_components(
                    flyingmouse_runtime, libreoffice_path, local_office_inputs),
                'detail': office_detail,
            },
            'playwright': {
                'id': 'playwright',
                'name': '网页自动化',
                'available': playwright_ready and chromium_ready,
                'detail': 'Playwright 与 Chromium 已就绪' if playwright_ready and chromium_ready else '需要安装 Playwright Chromium 内核',
            },
            'flyingmouse': {
                'id': 'flyingmouse',
                'name': '全格式转换引擎',
                'available': bool(flyingmouse_runtime.get('available')),
                'nativeImages': native_image_targets(),
                'detail': flyingmouse_runtime.get('detail') or '未检测到 FlyingMouse Format',
            },
        }
        return api_success(platform=Config.appSystem, capabilities=capabilities)
