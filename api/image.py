#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
图片处理相关 API
"""
from __future__ import annotations

import math
import tempfile
from pathlib import Path
from typing import Dict, List

from PIL import Image, ImageFont

from api.core.context import TaskCancelled, checkpoint, iter_progress
from api.core.image_compression import compress_image
from api.core.image_conversion import FORMAT_SPECS, normalize_format, save_image, supported_formats
from api.core.image_effects import apply_watermark, rotate_image
from api.core.image_layout import concat_images
from api.core.image_pdf import images_to_pdf
from api.core.image_rename import rename_images, undo_images
from api.core.image_render import (
    FIRST_FRAME,
    check_dimensions,
    frame_note,
    icon_size,
    image_profile,
    number,
    png_data_url,
    read_image,
)
from api.core.outputs import generated_name, write_output
from api.utils import (
    api_error,
    api_success,
    ensure_file_path,
    ensure_files_payload,
)
from pyapp.config.config import Config


class ImageTool:
    """图片相关功能"""

    def _validate(self, options: Dict | None) -> Dict:
        if options is None:
            return {}
        if not isinstance(options, dict):
            raise ValueError('参数格式错误')
        return options

    def _prepare_output_dir(self, files: List[Path], preferred: str | None, suffix: str) -> Path:
        output = Path(preferred).expanduser() if preferred else files[0].parent / suffix
        if output.exists() and not output.is_dir():
            raise ValueError('指定的输出路径不是目录')
        # The atomic publisher creates this folder only when writing an output.
        return output

    def _get_dialog_extensions(self) -> List[str]:
        readable = supported_formats(include_svg=False, save_only=False)
        return [suffix for key in readable for suffix in FORMAT_SPECS[key]['extensions']]

    def _build_filter_text(self) -> str:
        suffixes = self._get_dialog_extensions()
        if not suffixes:
            suffixes = ['.png', '.jpg', '.jpeg', '.webp', '.bmp', '.tiff']
        joined = ';'.join(f'*{suffix}' for suffix in suffixes)
        return f'图片 ({joined})'

    def _build_output_name(self, file_path: Path, fmt: str, keep_name: bool = True) -> str:
        suffix = FORMAT_SPECS[fmt]['extensions'][0]
        return generated_name(file_path.stem, '' if keep_name else '_converted', suffix)

    @staticmethod
    def _resolve_font(size: int, font_path: str | None) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
        if font_path:
            try:
                return ImageFont.truetype(str(ensure_file_path(font_path)), size)
            except OSError as exc:
                raise ValueError('无法读取指定的水印字体，请重新选择字体文件') from exc
        for candidate in ('msyh.ttc', 'msyh.ttf', 'Microsoft YaHei.ttf', 'PingFang.ttc',
                          '/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc',
                          '/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc', 'Arial.ttf', 'DejaVuSans.ttf'):
            try:
                return ImageFont.truetype(candidate, size)
            except (OSError, ValueError):
                continue
        return ImageFont.load_default(size=size)

    def _ensure_single_file(self, options: Dict) -> Path:
        raw = options.get('file')
        if isinstance(raw, dict):
            raw = raw.get('path')
        if raw:
            return ensure_file_path(raw)
        files = ensure_files_payload(options)
        if len(files) != 1:
            raise ValueError('裁剪只能选择一张图片')
        return files[0]

    @staticmethod
    def _parse_ratio(value, width, height):
        if not width or not height:
            try:
                width, height = str(value or '1:1').split(':', 1)
            except ValueError as exc:
                raise ValueError('裁剪比例应填写为 4:3 这样的宽高比') from exc
        try:
            ratio = float(width) / float(height)
            if not math.isfinite(ratio) or min(float(width), float(height)) <= 0:
                raise ValueError
        except (TypeError, ValueError, ZeroDivisionError, OverflowError) as exc:
            raise ValueError('裁剪比例的宽和高必须为正数') from exc
        return ratio

    def image_supported_formats(self, options: Dict | None = None):
        """返回当前运行环境可读写的图片格式能力"""
        try:
            convert_formats = [
                {
                    'label': FORMAT_SPECS[key]['label'],
                    'value': key,
                }
                for key in supported_formats()
            ]
            raster_formats = [item for item in convert_formats if item['value'] != 'svg']
            return api_success(
                '已获取图片格式能力',
                convertFormats=convert_formats,
                rasterFormats=raster_formats,
                fileDialogFilter=self._build_filter_text(),
                inputExtensions=[suffix.lstrip('.') for suffix in self._get_dialog_extensions()],
            )
        except Exception as exc:
            return api_error(f'获取图片格式能力失败：{exc}')

    def image_format_convert(self, options: Dict | None = None):
        """按显示方向导出静态图片。"""
        try:
            opts = self._validate(options)
            files = ensure_files_payload(opts)
            fmt = normalize_format(opts.get('targetFormat', 'png'))
            if fmt not in supported_formats():
                raise ValueError('不支持的目标格式')
            quality = number(opts, 'quality', None, 1, 100)
            output_dir = self._prepare_output_dir(files, opts.get('outputDir'), 'image_convert')
            rewritten, items = [], []
            for file_path in iter_progress(files, '正在转换图片格式'):
                with read_image(file_path) as (image, animated):
                    dest = output_dir / self._build_output_name(file_path, fmt, opts.get('keepName', True))
                    note = frame_note(animated)
                    if fmt == 'svg':
                        # This is an embedded raster, not vector tracing.
                        png = png_data_url(image.convert('RGBA'))
                        svg = (
                            f'<svg xmlns="http://www.w3.org/2000/svg" width="{image.width}" height="{image.height}">'
                            f'<image href="{png}" width="{image.width}" height="{image.height}"/></svg>'
                        )
                        dest = write_output(dest, lambda target: target.write_text(svg, encoding='utf-8'))
                        note = '。'.join(filter(None, [note, 'SVG 内嵌 PNG 位图']))
                    else:
                        dest = save_image(image, dest, fmt, quality)
                    rewritten.append(str(dest))
                    size = icon_size(*image.size, fmt)
                    if size != image.size:
                        note = '。'.join(filter(None, [note, '图标按比例放入方形画布']))
                    items.append({'source': str(file_path), 'output': str(dest), 'note': note,
                                  'width': size[0], 'height': size[1], 'outputFormat': fmt})
            return api_success(f'已转换 {len(rewritten)} 个文件', files=rewritten, items=items, outputDir=str(output_dir))
        except TaskCancelled:
            raise
        except Exception as exc:
            return api_error(f'转换失败：{exc}')

    def image_batch_compress(self, options: Dict | None = None):
        """按测得的输出字节报告是否达到目标，原图始终保留。"""
        try:
            opts = self._validate(options)
            files = ensure_files_payload(opts)
            output_dir = self._prepare_output_dir(files, opts.get('outputDir'), 'image_compress')
            items = [compress_image(path, output_dir, opts, save_image)
                     for path in iter_progress(files, '正在压缩图片')]
            misses = sum(not item['targetMet'] for item in items)
            message = f'已压缩 {len(items)} 个文件'
            if misses:
                message += f'，{misses} 个未达到目标体积'
            return api_success(message, items=items, outputDir=str(output_dir))
        except TaskCancelled:
            raise
        except Exception as exc:
            return api_error(f'压缩失败：{exc}')

    def image_operation_preview(self, options=None):
        """Render a single input through the actual export processor."""
        try:
            opts = self._validate(options)
            method = opts.get('method')
            if method not in {'image_batch_compress', 'image_add_watermark', 'image_rotate_flip', 'image_crop', 'image_format_convert'}:
                raise ValueError('此操作不支持图片效果预览')
            params = dict(opts.get('options') or {})
            raw = params.get('files') or params.get('file') or params.get('filePath')
            source = ensure_file_path(raw[0] if isinstance(raw, (list, tuple)) and raw else raw)
            params.update(files=[str(source)], file=str(source))
            params.pop('outputPath', None)
            with tempfile.TemporaryDirectory(prefix='ppx-image-preview-') as directory:
                params.update(outputDir=directory, outputName='preview')
                result = getattr(self, method)(params)
                if result.get('code') != 0:
                    return result
                item = (result.get('items') or [None])[0]
                target = Path((item or {}).get('output') or result.get('file') or '')
                if not target.is_file():
                    raise ValueError('未生成可预览的图片')
                rotation = params.get('rotation') if method == 'image_crop' else 0
                before = self.image_preview({'file': str(source), 'maxSize': 1000, 'rotation': rotation})
                after = before if target.suffix.lower() == '.svg' else self.image_preview({'file': str(target), 'maxSize': 1000})
                for side in (before, after):
                    if side.get('code') != 0:
                        return side
                details = {key: value for key, value in (item or {}).items() if key != 'output'}
                return api_success('已按当前参数生成单图预览', before=before, after=after,
                                   sourceBytes=source.stat().st_size, outputBytes=target.stat().st_size,
                                   source=str(source), item=details, warnings=result.get('warnings', []))
        except TaskCancelled:
            raise
        except Exception as exc:
            return api_error(f'效果预览失败：{exc}')

    def image_preview(self, options: Dict | None = None):
        """预览与裁剪使用同一方向和原始尺寸，返回原图版本供导出时核对。"""
        try:
            opts = self._validate(options)
            file_path = ensure_file_path(opts.get('file') or opts.get('path'))
            max_size = max(256, min(int(opts.get('maxSize') or 1920), 8192))
            rotation = number(opts, 'rotation', 0, 0, 270)
            (width, height), revision = image_profile(file_path)
            if rotation in {90, 270}:
                width, height = height, width
            with read_image(file_path, rotation=rotation, mode='auto', expected=revision,
                            decode_limit=(max_size, max_size)) as (image, animated):
                image.thumbnail((max_size, max_size), Image.Resampling.LANCZOS)
                return api_success('图片预览成功', preview=png_data_url(image), width=width, height=height,
                                   sourceFingerprint=revision, note=frame_note(animated))
        except TaskCancelled:
            raise
        except Exception as exc:
            return api_error(f'图片预览失败：{exc}')

    def _image_effect(self, options, *, watermark=False):
        opts = self._validate(options)
        files = ensure_files_payload(opts)
        folder = 'image_watermark' if watermark else 'image_rotate'
        output_dir = self._prepare_output_dir(files, opts.get('outputDir'), folder)
        tag = 'wm' if watermark else str(opts.get('operation') or 'rotate90').lower()
        items = []
        for path in iter_progress(files, '正在添加水印' if watermark else '正在旋转或翻转图片'):
            with read_image(path, mode='RGBA' if watermark else 'auto') as (image, animated):
                fmt = normalize_format(path.suffix)
                extension = path.suffix or '.png'
                note = frame_note(animated)
                if fmt not in supported_formats(include_svg=False):
                    fmt, extension = 'png', '.png'
                    note = '。'.join(filter(None, [note, '原格式不可写，已使用 PNG']))
                item = {'source': str(path), 'note': note}
                if watermark:
                    stamp_width, stamp_height = apply_watermark(image, opts, self._resolve_font)
                    item.update(stampWidth=stamp_width, stampHeight=stamp_height)
                    processed = image
                else:
                    processed = rotate_image(image, opts)
                checkpoint()
                try:
                    name = generated_name(path.stem, f'_{tag}', extension)
                    dest = save_image(processed, output_dir / name, fmt, quality=95)
                    size = icon_size(*processed.size, fmt)
                    if size != processed.size:
                        item['note'] = '。'.join(filter(None, [item['note'], '图标按比例放入方形画布']))
                    item.update(output=str(dest), width=size[0], height=size[1], outputFormat=fmt)
                    items.append(item)
                finally:
                    if processed is not image:
                        processed.close()
        return api_success(f'已处理 {len(items)} 张图片', files=[item['output'] for item in items],
                           items=items, outputDir=str(output_dir))

    def image_add_watermark(self, options: Dict | None = None):
        """批量添加文字或图片水印。"""
        try:
            return self._image_effect(options, watermark=True)
        except TaskCancelled:
            raise
        except Exception as exc:
            return api_error(f'水印处理失败：{exc}')

    def image_crop(self, options: Dict | None = None):
        """在与预览相同的显示坐标内裁剪，再按需缩放或转换格式。"""
        try:
            opts = self._validate(options)
            source = self._ensure_single_file(opts)
            output_dir = self._prepare_output_dir([source], opts.get('outputDir'), 'image_crop')
            mode = str(opts.get('mode') or 'custom').lower()
            rotation = number(opts, 'rotation', 0, 0, 270)
            output_width = number(opts, 'outputWidth', None, 1, 20000)
            output_height = number(opts, 'outputHeight', None, 1, 20000)
            if (output_width is None) != (output_height is None):
                raise ValueError('输出宽度和高度必须同时提供')
            requested = str(opts.get('outputFormat') or 'original').lower()
            fmt = normalize_format(source.suffix if requested == 'original' else requested)
            if fmt not in supported_formats(include_svg=False):
                raise ValueError('当前环境不能写入该格式，请将输出格式改为 PNG 或 JPEG')
            extension = source.suffix if requested == 'original' and source.suffix else '.' + fmt
            output_dpi = number(opts, 'outputDpi', None, 72, 1200)
            quality = number(opts, 'quality', 90, 1, 100)
            warnings = []
            if output_dpi and fmt not in {'jpg', 'png', 'tiff'}:
                warnings.append('所选格式不写入打印分辨率，像素尺寸不变')
                output_dpi = None
            if output_width:
                check_dimensions(output_width, output_height, fmt=fmt)
            with read_image(source, rotation=rotation, mode='auto', expected=opts.get('sourceFingerprint')) as (image, animated):
                if animated:
                    warnings.append(FIRST_FRAME)
                if mode == 'ratio':
                    ratio = self._parse_ratio(opts.get('ratio'), opts.get('ratioWidth'), opts.get('ratioHeight'))
                    if image.width / image.height >= ratio:
                        target_w, target_h = max(1, round(image.height * ratio)), image.height
                    else:
                        target_w, target_h = image.width, max(1, round(image.width / ratio))
                    x = (image.width - target_w) // 2
                    y = (image.height - target_h) // 2
                else:
                    x = max(0, min(int(opts.get('x') or 0), image.width - 1))
                    y = max(0, min(int(opts.get('y') or 0), image.height - 1))
                    target_w = max(1, min(int(opts.get('width') or image.width), image.width - x))
                    target_h = max(1, min(int(opts.get('height') or image.height), image.height - y))
                crop = {'x': x, 'y': y, 'width': target_w, 'height': target_h}
                cropped = image.crop((x, y, x + target_w, y + target_h))
                if output_width and cropped.size != (output_width, output_height):
                    if output_width > target_w or output_height > target_h:
                        warnings.append('选区已放大到指定尺寸，细节清晰度取决于原图')
                    cropped = cropped.resize((output_width, output_height), Image.Resampling.LANCZOS)
                dest = save_image(cropped, output_dir / generated_name(source.stem, '_crop', extension),
                                  fmt, quality=quality, dpi=output_dpi)
                size = icon_size(*cropped.size, fmt)
                if size != cropped.size:
                    warnings.append('图标按比例放入方形画布，如需指定像素尺寸，请改用 PNG 或 JPEG')
                return api_success('裁剪完成', file=str(dest), outputDir=str(output_dir), crop=crop,
                                   width=size[0], height=size[1], warnings=warnings,
                                   outputFormat=fmt, outputDpi=output_dpi, rotation=rotation)
        except TaskCancelled:
            raise
        except Exception as exc:
            return api_error(f'裁剪失败：{exc}')

    def image_rotate_flip(self, options: Dict | None = None):
        """按显示方向旋转或翻转图片。"""
        try:
            return self._image_effect(options)
        except TaskCancelled:
            raise
        except Exception as exc:
            return api_error(f'旋转/翻转失败：{exc}')

    def image_to_pdf(self, options: Dict | None = None):
        """预览选中的单页或按队列顺序输出完整 PDF。"""
        try:
            opts = self._validate(options)
            result = images_to_pdf(ensure_files_payload(opts), opts)
            message = f"已预览第 {result['previewPage']} 页" if result.get('dryRun') else 'PDF 导出完成'
            return api_success(message, **result)
        except TaskCancelled:
            raise
        except Exception as exc:
            return api_error(f'导出 PDF 失败：{exc}')

    def image_concat(self, options: Dict | None = None):
        """预览或导出长图和网格，按输入队列顺序排版。"""
        try:
            opts = self._validate(options)
            files = ensure_files_payload(opts)
            fmt = normalize_format(opts.get('outputFormat') or 'png')
            if fmt not in supported_formats(include_svg=False):
                raise ValueError('当前环境不支持该拼接格式，请选择 PNG 或 JPEG')
            output_dir = self._prepare_output_dir(files, opts.get('outputDir'), 'image_concat')
            result = concat_images(files, opts, output_dir, fmt, save_image)
            return api_success('已生成拼接预览' if result['dryRun'] else '图片拼接完成', **result)
        except TaskCancelled:
            raise
        except Exception as exc:
            return api_error(f'拼接失败：{exc}')

    def image_batch_rename(self, options: Dict | None = None):
        """按队列原序号预览或执行图片命名。"""
        try:
            from api.file import FileTool
            return rename_images(self._validate(options), Path(Config.appDataDir), FileTool._hash_file)
        except TaskCancelled:
            raise
        except Exception as exc:
            return api_error(f'批量重命名失败：{exc}')

    def image_batch_rename_undo(self, options=None):
        """校验内容和原件后撤销图片命名。"""
        try:
            from api.file import FileTool
            return undo_images(self._validate(options), Path(Config.appDataDir), FileTool._hash_file)
        except TaskCancelled:
            raise
        except Exception as exc:
            return api_error(f'撤销失败：{exc}')
