#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
图片处理相关 API
"""
from __future__ import annotations

import base64
import io
import json
import math
import shutil
import tempfile
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Sequence, Tuple

from PIL import Image, ImageColor, ImageDraw, ImageEnhance, ImageFont, ImageOps

from api.core.context import checkpoint, iter_progress
from api.core.journal import save_manifest
from api.core.outputs import atomic_output, write_output
from api.utils import (
    api_error,
    api_success,
    ensure_file_path,
    ensure_files_payload,
    format_bytes,
)
from pyapp.config.config import Config


class ImageTool:
    """图片相关功能"""

    _format_specs = {
        'png': {'label': 'PNG', 'pil': 'PNG', 'extensions': ('.png', '.apng')},
        'jpg': {'label': 'JPG', 'pil': 'JPEG', 'extensions': ('.jpg', '.jpeg', '.jpe', '.jfif')},
        'webp': {'label': 'WEBP', 'pil': 'WEBP', 'extensions': ('.webp',)},
        'bmp': {'label': 'BMP', 'pil': 'BMP', 'extensions': ('.bmp', '.dib')},
        'tiff': {'label': 'TIFF', 'pil': 'TIFF', 'extensions': ('.tif', '.tiff')},
        'gif': {'label': 'GIF', 'pil': 'GIF', 'extensions': ('.gif',)},
        'svg': {'label': 'SVG', 'pil': None, 'extensions': ('.svg',)},
        'avif': {'label': 'AVIF', 'pil': 'AVIF', 'extensions': ('.avif', '.avifs')},
        'ico': {'label': 'ICO', 'pil': 'ICO', 'extensions': ('.ico',)},
        'icns': {'label': 'ICNS', 'pil': 'ICNS', 'extensions': ('.icns',)},
        'tga': {'label': 'TGA', 'pil': 'TGA', 'extensions': ('.tga', '.icb', '.vda', '.vst')},
        'qoi': {'label': 'QOI', 'pil': 'QOI', 'extensions': ('.qoi',)},
        'ppm': {'label': 'PPM', 'pil': 'PPM', 'extensions': ('.ppm', '.pnm', '.pbm', '.pgm', '.pfm')},
        'jp2': {'label': 'JP2', 'pil': 'JPEG2000', 'extensions': ('.jp2', '.j2k', '.j2c', '.jpc', '.jpf', '.jpx')},
    }
    _format_order = ('png', 'jpg', 'webp', 'bmp', 'tiff', 'gif', 'svg', 'avif', 'ico', 'icns', 'tga', 'qoi', 'ppm', 'jp2')
    _page_sizes = {
        'a4': (2480, 3508),   # 300 DPI
        'a5': (1748, 2480),
        'letter': (2550, 3300),
        'a3': (3508, 4961),
        'square': (3000, 3000),
        'slide_16_9': (3508, 1973),
    }

    def _validate(self, options: Dict | None) -> Dict:
        if options is None:
            return {}
        if not isinstance(options, dict):
            raise ValueError('参数格式错误')
        return options

    def _prepare_output_dir(self, files: List[Path], preferred: str | None, suffix: str) -> Path:
        if preferred:
            output = Path(preferred)
            output.mkdir(parents=True, exist_ok=True)
            return output
        base = files[0].parent / suffix
        base.mkdir(parents=True, exist_ok=True)
        return base

    def _get_format_spec(self, fmt: str | None) -> Dict | None:
        normalized = self._normalize_format(fmt)
        return self._format_specs.get(normalized)

    def _normalize_format(self, fmt: str | None) -> str:
        value = str(fmt or 'png').lower().lstrip('.')
        for key, spec in self._format_specs.items():
            if value == key:
                return key
            aliases = {suffix.lstrip('.').lower() for suffix in spec.get('extensions', ())}
            if value in aliases:
                return key
        return value

    def _get_supported_format_keys(self, include_svg: bool = True, save_only: bool = True) -> List[str]:
        Image.init()
        registry = Image.SAVE if save_only else Image.OPEN
        available = set(registry.keys())
        supported: List[str] = []
        for key in self._format_order:
            spec = self._format_specs[key]
            pil_format = spec.get('pil')
            if key == 'svg':
                if include_svg:
                    supported.append(key)
                continue
            if pil_format and pil_format in available:
                supported.append(key)
        return supported

    def _is_supported_format(self, fmt: str | None, include_svg: bool = True, save_only: bool = True) -> bool:
        normalized = self._normalize_format(fmt)
        return normalized in self._get_supported_format_keys(include_svg=include_svg, save_only=save_only)

    def _get_dialog_extensions(self) -> List[str]:
        Image.init()
        available = set(Image.OPEN.keys())
        suffixes: List[str] = []
        for key in self._format_order:
            if key == 'svg':
                continue
            spec = self._format_specs[key]
            pil_format = spec.get('pil')
            if pil_format and pil_format in available:
                suffixes.extend(spec.get('extensions', ()))
        seen = set()
        deduped: List[str] = []
        for suffix in suffixes:
            lowered = suffix.lower()
            if lowered in seen:
                continue
            seen.add(lowered)
            deduped.append(lowered)
        return deduped

    def _build_filter_text(self) -> str:
        suffixes = self._get_dialog_extensions()
        if not suffixes:
            suffixes = ['.png', '.jpg', '.jpeg', '.webp', '.bmp', '.tiff']
        joined = ';'.join(f'*{suffix}' for suffix in suffixes)
        return f'图片 ({joined})'

    def _build_output_name(self, file_path: Path, fmt: str, keep_name: bool = True) -> str:
        spec = self._get_format_spec(fmt)
        suffix = (spec or {}).get('extensions', (f'.{fmt}',))[0]
        if keep_name:
            return f'{file_path.stem}{suffix}'
        return f'{file_path.stem}_converted{suffix}'

    def _save_image(
        self,
        image: Image.Image,
        dest: Path,
        fmt: str,
        quality: int | None = None,
        dpi: int | None = None,
    ):
        """Persist image with reasonable defaults and Pillow-compatible format names."""
        save_kwargs = {}
        fmt = self._normalize_format(fmt)
        spec = self._get_format_spec(fmt)
        if not spec:
            raise ValueError(f'不支持的目标格式：{fmt}')
        pil_format = spec.get('pil')
        if not pil_format:
            raise ValueError(f'格式 {fmt} 需要使用专用导出逻辑')

        if fmt in {'jpg', 'jpeg'}:
            # JPEG does not support alpha; always save as RGB
            image = image.convert('RGB')
            if quality:
                save_kwargs['quality'] = max(30, min(quality, 100))
            save_kwargs.setdefault('optimize', True)
        elif fmt in {'webp', 'avif'} and quality:
            save_kwargs['quality'] = max(30, min(quality, 100))
        elif fmt in {'ppm', 'jp2'}:
            image = image.convert('RGB')
        if fmt == 'png':
            save_kwargs.setdefault('compress_level', 6)
        if dpi and fmt in {'jpg', 'png', 'tiff'}:
            save_kwargs['dpi'] = (dpi, dpi)

        return write_output(dest, lambda target: image.save(target, pil_format, **save_kwargs))

    def _resolve_font(self, size: int, font_path: str | None) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
        candidates = []
        if font_path:
            candidates.append(font_path)
        candidates.extend([
            'msyh.ttc',
            'msyh.ttf',
            'Microsoft YaHei.ttf',
            'PingFang.ttc',
            'Arial.ttf',
        ])
        for candidate in candidates:
            if not candidate:
                continue
            try:
                return ImageFont.truetype(candidate, size)
            except (OSError, ValueError):
                continue
        return ImageFont.load_default()

    def _parse_color(self, value: str | None) -> Tuple[int, int, int]:
        try:
            return ImageColor.getrgb(value or '#FFFFFF')
        except ValueError:
            return 255, 255, 255

    def _resolve_position(
        self,
        base_size: Tuple[int, int],
        overlay_size: Tuple[int, int],
        position: str,
        margin: int = 24,
    ) -> Tuple[int, int]:
        width, height = base_size
        mark_w, mark_h = overlay_size
        pos = (position or 'bottom-right').lower()
        max_x = max(0, width - mark_w)
        max_y = max(0, height - mark_h)
        inset_x = min(max(0, margin), max_x)
        inset_y = min(max(0, margin), max_y)

        if 'left' in pos:
            x = inset_x
        elif 'right' in pos:
            x = max(0, width - mark_w - margin)
        else:
            x = min(max_x, max(0, (width - mark_w) // 2))

        if 'top' in pos:
            y = inset_y
        elif 'bottom' in pos:
            y = max(0, height - mark_h - margin)
        else:
            y = min(max_y, max(0, (height - mark_h) // 2))
        return x, y

    def _ensure_single_file(self, options: Dict) -> Path:
        raw = options.get('file')
        if isinstance(raw, dict):
            raw = raw.get('path')
        if raw:
            return ensure_file_path(raw)
        files = ensure_files_payload(options)
        return files[0]

    def _chunk(self, items: Sequence[Path], size: int) -> List[List[Path]]:
        return [list(items[idx: idx + size]) for idx in range(0, len(items), size)]

    def _resolve_page_size(self, options: Dict) -> Tuple[int, int]:
        label = str(options.get('pageSize', 'a4')).lower()
        if label == 'custom':
            width = max(300, int(options.get('customWidth') or 2480))
            height = max(300, int(options.get('customHeight') or 3508))
            return width, height
        return self._page_sizes.get(label, self._page_sizes['a4'])

    def _parse_ratio(self, value: str | None, width: int | None, height: int | None) -> Tuple[int, int]:
        if width and height:
            return max(1, width), max(1, height)
        if not value:
            return 1, 1
        try:
            part_a, part_b = value.split(':', 1)
            return max(1, int(part_a)), max(1, int(part_b))
        except (ValueError, TypeError):
            return 1, 1

    def _align_offset(self, container: int, item: int, align: str) -> int:
        mode = (align or 'center').lower()
        if mode in {'start', 'top', 'left'}:
            return 0
        if mode in {'end', 'bottom', 'right'}:
            return max(0, container - item)
        return max(0, (container - item) // 2)

    def image_supported_formats(self, options: Dict | None = None):
        """返回当前运行环境可读写的图片格式能力"""
        try:
            convert_formats = [
                {
                    'label': self._format_specs[key]['label'],
                    'value': key,
                }
                for key in self._get_supported_format_keys(include_svg=True, save_only=True)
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

    # -------------------- P0 功能 --------------------

    def image_format_convert(self, options: Dict | None = None):
        """图片格式转换"""
        try:
            opts = self._validate(options)
            files = ensure_files_payload(opts)
            fmt = self._normalize_format(opts.get('targetFormat', 'png'))
            if not self._is_supported_format(fmt, include_svg=True, save_only=True):
                raise ValueError('不支持的目标格式')
            quality = opts.get('quality')
            try:
                quality = int(quality) if quality is not None else None
            except (TypeError, ValueError):
                quality = None

            output_dir = self._prepare_output_dir(files, opts.get('outputDir'), 'image_convert')
            keep_name = bool(opts.get('keepName', True))
            rewritten = []
            for file_path in files:
                with Image.open(file_path) as image:
                    image = ImageOps.exif_transpose(image)
                    checkpoint()
                    dest_name = self._build_output_name(file_path, fmt, keep_name)
                    dest = output_dir / dest_name
                    if fmt == 'svg':
                        # 使用简单矢量包装：将位图嵌入 SVG 作为 base64 PNG，避免额外依赖
                        rgb = image.convert('RGB')
                        buffer = io.BytesIO()
                        rgb.save(buffer, format='PNG')
                        encoded = base64.b64encode(buffer.getvalue()).decode('ascii')
                        svg = (
                            f'<svg xmlns="http://www.w3.org/2000/svg" '
                            f'width="{rgb.width}" height="{rgb.height}">'
                            f'<image href="data:image/png;base64,{encoded}" '
                            f'width="{rgb.width}" height="{rgb.height}"/></svg>'
                        )
                        dest = write_output(dest, lambda target: target.write_text(svg, encoding='utf-8'))
                    else:
                        dest = self._save_image(image, dest, fmt, quality)
                    rewritten.append(str(dest))
            return api_success(f'已转换 {len(rewritten)} 个文件', files=rewritten, outputDir=str(output_dir))
        except Exception as exc:
            return api_error(f'转换失败：{exc}')

    def image_batch_compress(self, options: Dict | None = None):
        """批量压缩"""
        try:
            opts = self._validate(options)
            files = ensure_files_payload(opts)
            mode = opts.get('mode', 'quality')
            output_dir = self._prepare_output_dir(files, opts.get('outputDir'), 'image_compress')
            quality = int(opts.get('quality') or 80)
            quality = max(30, min(quality, 95))
            target_kb = opts.get('targetSizeKB')
            if target_kb:
                target_kb = max(16, int(target_kb))
            try:
                max_w = max(0, int(opts.get('maxWidth') or 0))
            except (TypeError, ValueError):
                max_w = 0
            try:
                max_h = max(0, int(opts.get('maxHeight') or 0))
            except (TypeError, ValueError):
                max_h = 0

            results = []
            reserved_destinations = set()
            for file_path in files:
                with Image.open(file_path) as image:
                    image = ImageOps.exif_transpose(image)
                    checkpoint()
                    orig_w, orig_h = image.size
                    if (max_w > 0 and orig_w > max_w) or (max_h > 0 and orig_h > max_h):
                        image = image.copy()
                        image.thumbnail((max_w if max_w > 0 else 999999, max_h if max_h > 0 else 999999), Image.LANCZOS)
                    transparent = 'A' in image.getbands() or 'transparency' in image.info
                    buffer = io.BytesIO()
                    if mode == 'size' and target_kb:
                        for level in range(quality, 24, -5):
                            buffer.seek(0)
                            buffer.truncate(0)
                            image.convert('RGBA' if transparent else 'RGB').save(buffer, 'WEBP' if transparent else 'JPEG', quality=level)
                            size_kb = buffer.tell() / 1024
                            if size_kb <= target_kb:
                                break
                        save_bytes = buffer.getvalue()
                        save_image = None
                    else:
                        save_bytes = None
                        save_image = image
                    # Size-target compression is always encoded as JPEG, so its
                    # filename must not retain the source image's extension.
                    dest_suffix = ('.webp' if transparent else '.jpg') if mode == 'size' and target_kb else (
                        file_path.suffix if file_path.suffix.lower() in {'.jpg', '.jpeg', '.png', '.webp'} else '.jpg'
                    )
                    dest = output_dir / f'{file_path.stem}_compress{dest_suffix}'
                    index = 2
                    while dest.exists() or dest.is_symlink() or dest in reserved_destinations:
                        dest = output_dir / f'{file_path.stem}_compress_{index}{dest_suffix}'
                        index += 1
                    reserved_destinations.add(dest)
                    if mode == 'size' and target_kb:
                        dest = write_output(dest, lambda target: target.write_bytes(save_bytes if save_bytes is not None else buffer.getvalue()))
                    else:
                        dest = self._save_image(save_image, dest, dest_suffix.lstrip('.'), quality)
                    results.append({
                        'source': str(file_path),
                        'output': str(dest),
                        'originalSize': format_bytes(file_path.stat().st_size),
                        'compressedSize': format_bytes(dest.stat().st_size),
                        'dimensions': f'{orig_w}×{orig_h}' if (orig_w, orig_h) == image.size else f'{orig_w}×{orig_h} → {image.width}×{image.height}',
                        'targetMet': not target_kb or dest.stat().st_size <= target_kb * 1024,
                        'alphaPreserved': transparent and dest_suffix in {'.png', '.webp'},
                    })
            return api_success(f'已压缩 {len(results)} 个文件', items=results, outputDir=str(output_dir))
        except Exception as exc:
            return api_error(f'压缩失败：{exc}')

    # -------------------- Phase 2 功能 --------------------

    def image_operation_preview(self, options=None):
        """Render one input through the same processor used for export."""
        try:
            opts = self._validate(options)
            method = opts.get('method')
            if method not in {'image_batch_compress', 'image_add_watermark', 'image_rotate_flip', 'image_crop', 'image_format_convert'}:
                raise ValueError('此操作不支持图片效果预览')
            params = dict(opts.get('options') or {})
            raw_files = params.get('files') or [params.get('file') or params.get('filePath')]
            source = ensure_file_path(raw_files[0])
            params.update(files=[str(source)], file=str(source))
            params.pop('outputPath', None)
            with tempfile.TemporaryDirectory(prefix='ppx-image-preview-') as directory:
                params.update(outputDir=directory, outputName='preview')
                result = getattr(self, method)(params)
                if result.get('code') != 0:
                    return result
                outputs = list(Path(directory).glob('*'))
                target = next((path for path in outputs if path.is_file()), None)
                if target is None:
                    raise ValueError('未生成可预览的图片')
                before = self.image_preview({'file': str(source), 'maxSize': 1000})
                after = self.image_preview({'file': str(target), 'maxSize': 1000})
                return api_success('仅预览队列中的第一张图片；执行时应用到整个队列', before=before, after=after,
                                   sourceBytes=source.stat().st_size, outputBytes=target.stat().st_size,
                                   source=str(source), item=result.get('items', [None])[0])
        except Exception as exc:
            return api_error(f'效果预览失败：{exc}')

    def image_preview(self, options: Dict | None = None):
        """图片预览 - 返回 data URL，支持避免跨域的 file:/// 资源"""
        try:
            opts = self._validate(options)
            # 支持 file / path 两种参数字段
            file_path = ensure_file_path(opts.get('file') or opts.get('path'))
            try:
                max_size = int(opts.get('maxSize') or 1920)
            except (TypeError, ValueError):
                max_size = 1920
            max_size = max(256, min(max_size, 8192))

            with Image.open(file_path) as source_image:
                img = ImageOps.exif_transpose(source_image).convert('RGBA')
                orig_w, orig_h = img.size
                # 当图片尺寸超过阈值时，缩小以减轻前端的渲染负担
                if max(orig_w, orig_h) > max_size:
                    img.thumbnail((max_size, max_size), Image.LANCZOS)

                buffer = io.BytesIO()
                img.save(buffer, format='PNG')
                encoded = base64.b64encode(buffer.getvalue()).decode('ascii')

            preview = f'data:image/png;base64,{encoded}'
            return api_success('图片预览成功', preview=preview, width=orig_w, height=orig_h)
        except Exception as exc:
            return api_error(f'图片预览失败：{exc}')

    def image_add_watermark(self, options: Dict | None = None):
        """批量添加文字或图片水印，支持平铺与旋转"""
        try:
            opts = self._validate(options)
            files = ensure_files_payload(opts)
            output_dir = self._prepare_output_dir(files, opts.get('outputDir'), 'image_watermark')
            watermark_type = str(opts.get('watermarkType', 'text')).lower()
            position = str(opts.get('position', 'bottom-right')).lower()
            opacity = max(5, min(int(opts.get('opacity') or 60), 100))
            font_size = max(8, int(opts.get('fontSize') or 32))
            color = self._parse_color(opts.get('color'))

            # 平铺与旋转参数
            tile = bool(opts.get('tile', False))
            try:
                tile_spacing = int(opts.get('tileSpacing') or 80)
            except (TypeError, ValueError):
                tile_spacing = 80
            tile_spacing = max(0, min(tile_spacing, 2000))
            try:
                rotation = float(opts.get('rotation') or 0.0)
            except (TypeError, ValueError):
                rotation = 0.0
            rotation = max(-180.0, min(rotation, 180.0))

            results: List[str] = []

            wm_image_path = opts.get('watermarkImage')
            if isinstance(wm_image_path, dict):
                wm_image_path = wm_image_path.get('path')
            watermark_image = ensure_file_path(wm_image_path) if wm_image_path else None

            for file_path in files:
                with Image.open(file_path).convert('RGBA') as base:
                    overlay = Image.new('RGBA', base.size, (255, 255, 255, 0))

                    # 准备单个水印图层
                    if watermark_type == 'image':
                        if not watermark_image:
                            raise ValueError('请提供水印图片')
                        with Image.open(watermark_image).convert('RGBA') as wm:
                            scale_percent = float(opts.get('scalePercent') or opts.get('scale') or 30)
                            scale_percent = max(5.0, min(scale_percent, 100.0)) / 100.0
                            target_width = max(10, int(base.width * scale_percent))
                            target_height = max(10, int(target_width * wm.height / wm.width))
                            stamp = wm.resize((target_width, target_height), Image.LANCZOS)
                            alpha_layer = stamp.getchannel('A') if 'A' in stamp.getbands() else Image.new('L', stamp.size, 255)
                            enhancer = ImageEnhance.Brightness(alpha_layer)
                            stamp.putalpha(enhancer.enhance(opacity / 100.0))
                    else:
                        text_value = str(opts.get('text') or '').strip()
                        if not text_value:
                            raise ValueError('请输入文字水印内容')
                        font = self._resolve_font(font_size, opts.get('fontPath'))
                        # 先测量文本尺寸
                        temp_img = Image.new('RGBA', (10, 10), (255, 255, 255, 0))
                        temp_draw = ImageDraw.Draw(temp_img)
                        bbox = temp_draw.multiline_textbbox((0, 0), text_value, font=font)
                        mark_w = max(1, bbox[2] - bbox[0])
                        mark_h = max(1, bbox[3] - bbox[1])
                        # 在独立图层绘制文字
                        stamp = Image.new('RGBA', (mark_w, mark_h), (255, 255, 255, 0))
                        draw = ImageDraw.Draw(stamp)
                        draw.multiline_text(
                            (0, 0),
                            text_value,
                            font=font,
                            fill=(*color, int(255 * (opacity / 100.0))),
                            align='left',
                        )

                    # 旋转水印（如设置了角度）
                    if rotation and abs(rotation) > 0.1:
                        stamp = stamp.rotate(
                            rotation,
                            expand=True,
                            resample=Image.BICUBIC,
                            fillcolor=(0, 0, 0, 0),
                        )

                    stamp_w, stamp_h = stamp.size
                    if stamp_w <= 0 or stamp_h <= 0:
                        continue

                    if tile:
                        # 平铺模式：按间距覆盖整张图片
                        step_x = max(1, stamp_w + tile_spacing)
                        step_y = max(1, stamp_h + tile_spacing)
                        offset_x = max(0, tile_spacing // 2)
                        offset_y = max(0, tile_spacing // 2)
                        y = offset_y
                        while y < base.height:
                            x = offset_x
                            while x < base.width:
                                overlay.paste(stamp, (int(x), int(y)), stamp)
                                x += step_x
                            y += step_y
                    else:
                        # 单个水印：沿用九宫格定位
                        pos = self._resolve_position(base.size, stamp.size, position)
                        overlay.paste(stamp, pos, stamp)

                    composed = Image.alpha_composite(base, overlay)
                    fmt = file_path.suffix.lstrip('.').lower() or 'png'
                    dest = output_dir / f'{file_path.stem}_wm.{fmt}'
                    dest = self._save_image(composed, dest, fmt)
                    results.append(str(dest))

            return api_success(f'已完成{len(results)} 个文件水印', files=results, outputDir=str(output_dir))
        except Exception as exc:
            return api_error(f'水印处理失败：{exc}')

    def image_crop(self, options: Dict | None = None):
        """图片裁剪，支持按选区裁剪并输出为指定像素尺寸"""
        try:
            opts = self._validate(options)
            source = self._ensure_single_file(opts)
            output_dir = self._prepare_output_dir([source], opts.get('outputDir'), 'image_crop')
            mode = str(opts.get('mode', 'custom')).lower()

            output_width = opts.get('outputWidth')
            output_height = opts.get('outputHeight')
            if output_width is not None or output_height is not None:
                if output_width is None or output_height is None:
                    raise ValueError('输出宽度和高度必须同时提供')
                output_width = int(output_width)
                output_height = int(output_height)
                if output_width < 1 or output_height < 1:
                    raise ValueError('输出尺寸必须大于 0')
                if output_width > 20000 or output_height > 20000:
                    raise ValueError('输出尺寸不能超过 20000 × 20000 像素')
                if output_width * output_height > 100_000_000:
                    raise ValueError('输出图片总像素不能超过 1 亿')

            output_dpi = opts.get('outputDpi')
            if output_dpi is not None:
                output_dpi = max(72, min(int(output_dpi), 1200))

            with Image.open(source) as source_image:
                image = ImageOps.exif_transpose(source_image)
                if mode == 'ratio':
                    ratio_w, ratio_h = self._parse_ratio(opts.get('ratio'), opts.get('ratioWidth'), opts.get('ratioHeight'))
                    base_w, base_h = image.size
                    target_w = base_w
                    target_h = int(target_w * ratio_h / ratio_w)
                    if target_h > base_h:
                        target_h = base_h
                        target_w = int(target_h * ratio_w / ratio_h)
                    x = max(0, (base_w - target_w) // 2)
                    y = max(0, (base_h - target_h) // 2)
                else:
                    x = max(0, min(int(opts.get('x') or 0), image.width - 1))
                    y = max(0, min(int(opts.get('y') or 0), image.height - 1))
                    width = int(opts.get('width') or image.width)
                    height = int(opts.get('height') or image.height)
                    target_w = max(1, min(width, image.width - x))
                    target_h = max(1, min(height, image.height - y))
                box = (x, y, x + target_w, y + target_h)
                cropped = image.crop(box)
                if output_width is not None and output_height is not None:
                    cropped = cropped.resize((output_width, output_height), Image.LANCZOS)
                dest = output_dir / f'{source.stem}_crop{source.suffix}'
                index = 2
                while dest.exists() or dest.is_symlink():
                    dest = output_dir / f'{source.stem}_crop_{index}{source.suffix}'
                    index += 1
                dest = self._save_image(
                    cropped,
                    dest,
                    source.suffix.lstrip('.') or 'png',
                    dpi=output_dpi,
                )
            return api_success(
                '裁剪完成',
                file=str(dest),
                outputDir=str(output_dir),
                width=cropped.width,
                height=cropped.height,
                crop={
                    'x': x,
                    'y': y,
                    'width': target_w,
                    'height': target_h,
                },
            )
        except Exception as exc:
            return api_error(f'裁剪失败：{exc}')

    def image_rotate_flip(self, options: Dict | None = None):
        """旋转/翻转"""
        try:
            opts = self._validate(options)
            files = ensure_files_payload(opts)
            operation = str(opts.get('operation', 'rotate90')).lower()
            angle = float(opts.get('angle') or 0.0)
            flip_horizontal = bool(opts.get('flipHorizontal'))
            flip_vertical = bool(opts.get('flipVertical'))
            output_dir = self._prepare_output_dir(files, opts.get('outputDir'), 'image_rotate')
            results = []
            for file_path in files:
                with Image.open(file_path) as image:
                    if operation == 'rotate180':
                        processed = image.rotate(180, expand=True)
                    elif operation == 'rotate270':
                        processed = image.rotate(270, expand=True)
                    elif operation == 'mirror':
                        processed = ImageOps.mirror(image)
                    elif operation == 'flip':
                        processed = ImageOps.flip(image)
                    elif operation == 'custom':
                        processed = image
                        if angle:
                            processed = processed.rotate(angle, expand=True)
                        if flip_horizontal:
                            processed = ImageOps.mirror(processed)
                        if flip_vertical:
                            processed = ImageOps.flip(processed)
                    else:
                        processed = image.rotate(90, expand=True)
                    dest = output_dir / f'{file_path.stem}_{operation}{file_path.suffix}'
                    dest = self._save_image(processed, dest, file_path.suffix.lstrip('.') or 'png')
                    results.append(str(dest))
            return api_success(f'已处理 {len(results)} 张图片', files=results, outputDir=str(output_dir))
        except Exception as exc:
            return api_error(f'旋转/翻转失败：{exc}')

    def image_to_pdf(self, options: Dict | None = None):
        """图片集合导出为 PDF"""
        try:
            opts = self._validate(options)
            files = ensure_files_payload(opts)
            per_page = int(opts.get('perPage') or 1)
            per_page = per_page if per_page in {1, 2, 4} else 1
            output_dir = self._prepare_output_dir(files, opts.get('outputDir'), 'image_pdf')
            page_width, page_height = self._resolve_page_size(opts)
            layout_map = {1: (1, 1), 2: (1, 2), 4: (2, 2)}
            columns, rows = layout_map.get(per_page, (1, 1))
            margin = int(opts.get('margin') or 36)

            pages: List[Image.Image] = []
            for chunk in self._chunk(files, per_page):
                canvas = Image.new('RGB', (page_width, page_height), 'white')
                cell_w = page_width // columns
                cell_h = page_height // rows
                for idx, img_path in enumerate(chunk):
                    row = idx // columns
                    col = idx % columns
                    region = (
                        col * cell_w + margin,
                        row * cell_h + margin,
                        (col + 1) * cell_w - margin,
                        (row + 1) * cell_h - margin,
                    )
                    max_w = max(10, region[2] - region[0])
                    max_h = max(10, region[3] - region[1])
                    with Image.open(img_path) as src:
                        prepared = src.convert('RGB')
                        fitted = ImageOps.contain(prepared, (max_w, max_h))
                    offset_x = region[0] + max(0, (max_w - fitted.width) // 2)
                    offset_y = region[1] + max(0, (max_h - fitted.height) // 2)
                    canvas.paste(fitted, (offset_x, offset_y))
                pages.append(canvas)

            filename = opts.get('outputName') or f'{files[0].stem}_merge.pdf'
            if not filename.lower().endswith('.pdf'):
                filename = f'{filename}.pdf'
            dest = output_dir / filename
            first, rest = pages[0], pages[1:]
            dest = write_output(dest, lambda target: first.save(target, 'PDF', save_all=bool(rest), append_images=rest))
            return api_success('PDF 导出完成', file=str(dest), outputDir=str(output_dir), pages=len(pages))
        except Exception as exc:
            return api_error(f'导出 PDF 失败：{exc}')

    # -------------------- P2 功能 --------------------

    def image_concat(self, options: Dict | None = None):
        """图片拼接"""
        try:
            opts = self._validate(options)
            files = ensure_files_payload(opts)
            layout = str(opts.get('direction', 'horizontal')).lower()
            if layout not in {'horizontal', 'vertical', 'grid'}:
                layout = 'horizontal'
            spacing = max(0, int(opts.get('spacing') or 0))
            align = str(opts.get('align', 'center')).lower()
            fmt = self._normalize_format(opts.get('outputFormat') or 'png')
            if not self._is_supported_format(fmt, include_svg=False, save_only=True):
                fmt = 'png'
            quality = None
            if opts.get('quality') is not None:
                try:
                    quality = int(opts.get('quality'))
                except (TypeError, ValueError):
                    quality = None
            bg_color = (*self._parse_color(opts.get('background') or '#ffffff'), 255)
            output_dir = self._prepare_output_dir(files, opts.get('outputDir'), 'image_concat')
            images: List[Image.Image] = []
            widths: List[int] = []
            heights: List[int] = []
            try:
                for path in files:
                    img = Image.open(path).convert('RGBA')
                    images.append(img)
                    widths.append(img.width)
                    heights.append(img.height)
                if layout == 'vertical':
                    canvas_width = max(widths)
                    canvas_height = sum(heights) + spacing * max(0, len(images) - 1)
                    canvas = Image.new('RGBA', (canvas_width, canvas_height), bg_color)
                    offset_y = 0
                    for img in images:
                        offset_x = self._align_offset(canvas_width, img.width, align)
                        canvas.paste(img, (offset_x, offset_y), img)
                        offset_y += img.height + spacing
                elif layout == 'grid':
                    columns = max(1, int(opts.get('columns') or 2))
                    max_width = max(widths)
                    max_height = max(heights)
                    rows = math.ceil(len(images) / columns)
                    canvas_width = columns * max_width + spacing * max(0, columns - 1)
                    canvas_height = rows * max_height + spacing * max(0, rows - 1)
                    canvas = Image.new('RGBA', (canvas_width, canvas_height), bg_color)
                    for idx, img in enumerate(images):
                        row = idx // columns
                        col = idx % columns
                        cell_x = col * (max_width + spacing)
                        cell_y = row * (max_height + spacing)
                        offset_x = cell_x + self._align_offset(max_width, img.width, 'center')
                        offset_y = cell_y + self._align_offset(max_height, img.height, 'center')
                        canvas.paste(img, (offset_x, offset_y), img)
                else:
                    canvas_width = sum(widths) + spacing * max(0, len(images) - 1)
                    canvas_height = max(heights)
                    canvas = Image.new('RGBA', (canvas_width, canvas_height), bg_color)
                    offset_x = 0
                    for img in images:
                        offset_y = self._align_offset(canvas_height, img.height, align)
                        canvas.paste(img, (offset_x, offset_y), img)
                        offset_x += img.width + spacing
            finally:
                for img in images:
                    img.close()
            dest_name = opts.get('outputName') or f'{files[0].stem}_concat.{fmt}'
            if not dest_name.lower().endswith(f'.{fmt}'):
                dest_name = f'{dest_name}.{fmt}'
            dest = output_dir / dest_name
            dest = self._save_image(canvas, dest, fmt, quality)
            return api_success('图片拼接完成', file=str(dest), outputDir=str(output_dir))
        except Exception as exc:
            return api_error(f'拼接失败：{exc}')

    def image_batch_rename(self, options: Dict | None = None):
        """图片批量重命名/复制"""
        try:
            opts = self._validate(options)
            files = ensure_files_payload(opts)
            mode = str(opts.get('mode', 'sequence')).lower()
            digits = max(1, int(opts.get('digits') or len(str(len(files) + 1))))
            start_index = int(opts.get('startIndex') or 1)
            prefix = opts.get('prefix') or 'img_'
            suffix = opts.get('suffix') or ''
            timestamp_fmt = opts.get('timestampFormat') or '%Y%m%d_%H%M%S'
            pattern = opts.get('pattern') or '{name}_{index}'
            keep_extension = bool(opts.get('keepExtension', True))
            override_ext = opts.get('extension')
            if override_ext:
                override_ext = override_ext if override_ext.startswith('.') else f'.{override_ext}'
            dry_run = bool(opts.get('dryRun', True))
            copy_mode = bool(opts.get('copyMode', False))
            output_dir = opts.get('outputDir')
            target_dir = None
            if output_dir:
                target_dir = Path(output_dir)
                target_dir.mkdir(parents=True, exist_ok=True)
            if copy_mode and target_dir is None:
                target_dir = self._prepare_output_dir(files, None, 'image_rename')
            operations: List[Dict[str, str]] = []
            skipped: List[str] = []
            failures = []
            planned = set()
            transaction = uuid.uuid4().hex
            manifest_path = Path(Config.appDataDir) / 'image-rename' / f'{transaction}.json'
            manifest = {'id': transaction, 'schemaVersion': 1, 'copyMode': copy_mode, 'mappings': []}
            timestamp_cache = datetime.now().strftime(timestamp_fmt)

            def build_name(path: Path, number: int) -> str:
                digits_str = str(number).zfill(digits)
                if mode == 'timestamp':
                    base = f'{prefix}{timestamp_cache}_{digits_str}{suffix}'
                elif mode == 'custom':
                    context = {
                        'index': digits_str,
                        'number': digits_str,
                        'name': path.stem,
                        'original': path.stem,
                        'timestamp': int(time.time()),
                        'datetime': timestamp_cache,
                    }
                    try:
                        base = pattern.format(**context)
                    except Exception:
                        base = f'{prefix}{digits_str}{suffix}'
                else:
                    base = f'{prefix}{digits_str}{suffix}'
                if keep_extension or not override_ext:
                    ext = path.suffix or '.png'
                else:
                    ext = override_ext
                return base + ext

            for offset, path in enumerate(iter_progress(files, '正在重命名图片')):
                index = start_index + offset
                new_name = build_name(path, index)
                if Path(new_name).name != new_name:
                    raise ValueError('文件名不能包含目录分隔符')
                if target_dir:
                    dest = target_dir / new_name
                else:
                    dest = path.with_name(new_name)
                if dest == path or dest.exists() or str(dest.resolve()) in planned:
                    skipped.append(str(path))
                    continue
                planned.add(str(dest.resolve()))
                record = {'from': str(path), 'to': str(dest), 'status': 'pending'}
                if dry_run:
                    operations.append(record)
                    continue
                manifest['mappings'].append(record)
                save_manifest(manifest_path, manifest)
                try:
                    from api.file import FileTool
                    record['signature'] = FileTool._hash_file(path)
                    save_manifest(manifest_path, manifest)
                    dest = write_output(dest, lambda target: shutil.copy2(path, target), allow_empty=True)
                    record['to'] = str(dest)
                    save_manifest(manifest_path, manifest)
                    if not copy_mode:
                        path.unlink()
                    record['status'] = 'done'
                    operations.append(record)
                except Exception as exc:
                    checkpoint()
                    record['status'] = 'failed'
                    failures.append({'input': str(path), 'error': str(exc)})
                finally:
                    save_manifest(manifest_path, manifest)
            message = '重命名预览' if dry_run else '批量重命名完成'
            payload = {
                'operations': operations,
                'skipped': skipped,
                'dryRun': dry_run,
                'transactionId': transaction, 'failures': failures, 'partial': bool(operations and failures),
                'code': 0 if operations or not failures else -1,
            }
            if target_dir:
                payload['outputDir'] = str(target_dir)
            return api_success(message, **payload)
        except Exception as exc:
            return api_error(f'批量重命名失败：{exc}')

    def image_batch_rename_undo(self, options=None):
        try:
            from api.file import FileTool
            transaction = str((options or {}).get('transactionId') or '')
            if not transaction or Path(transaction).name != transaction:
                raise ValueError('事务编号无效')
            manifest_path = Path(Config.appDataDir) / 'image-rename' / f'{transaction}.json'
            manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
            restored, skipped = [], []
            for record in iter_progress(manifest['mappings'], '正在撤销图片重命名'):
                if record.get('status') == 'undone':
                    continue
                source, target = Path(record['to']), Path(record['from'])
                if not source.is_file() or FileTool._hash_file(source) != record.get('signature') or (target.exists() and not manifest['copyMode']):
                    skipped.append(record)
                    continue
                if not manifest['copyMode']:
                    final = write_output(target, lambda dest: shutil.copy2(source, dest), allow_empty=True)
                    restored.append(str(final))
                source.unlink()
                record['status'] = 'undone'
                save_manifest(manifest_path, manifest)
            return api_success('撤销完成；冲突或已修改的文件保留', files=restored, skipped=skipped)
        except Exception as exc:
            return api_error(f'撤销失败：{exc}')
