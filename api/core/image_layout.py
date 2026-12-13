"""One geometry plan for the contact-sheet preview and full-resolution canvas."""
from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass
from pathlib import Path

from PIL import Image, ImageOps

from api.core.context import iter_progress
from api.core.image_render import (
    FIRST_FRAME,
    check_dimensions,
    icon_canvas,
    icon_size,
    image_profile,
    number,
    output_name,
    png_data_url,
    read_image,
    rgb_color,
)
from api.core.outputs import generated_name


@dataclass
class Tile:
    path: Path
    source_size: tuple
    revision: str
    left: int
    top: int
    width: int
    height: int


def _fit(source, width, height):
    ratio = min(width / source[0], height / source[1])
    return tuple(max(1, round(edge * ratio)) for edge in source)


def _plan(files, opts, fmt):
    layout = str(opts.get('direction') or 'horizontal').lower()
    mode = str(opts.get('sizeMode') or 'original').lower()
    order = str(opts.get('order') or 'row').lower()
    if layout not in {'horizontal', 'vertical', 'grid'} or mode not in {'original', 'fit', 'cover'}:
        raise ValueError('拼接布局或尺寸处理方式无效')
    if order not in {'row', 'column'}:
        raise ValueError('请选择按行或按列排布')
    spacing = number(opts, 'spacing', 0, 0, 10000)
    margin = number(opts, 'margin', 0, 0, 10000)
    align = str(opts.get('align') or 'center').lower()
    anchor = 0 if align in {'start', 'left', 'top'} else 1 if align in {'end', 'right', 'bottom'} else 0.5
    versions = [image_profile(path) for path in files]
    max_width = max(size[0] for size, _ in versions)
    max_height = max(size[1] for size, _ in versions)
    if mode != 'original':
        max_width = number(opts, 'cellWidth', max_width, 1, 50000)
        max_height = number(opts, 'cellHeight', max_height, 1, 50000)
    if layout == 'grid':
        columns = number(opts, 'columns', 2, 1, 1000)
    else:
        columns = 1 if layout == 'vertical' else len(files)
    rows = math.ceil(len(files) / columns)
    tiles = []
    cursor = margin
    for index, (path, (source, version)) in enumerate(zip(files, versions, strict=True)):
        width, height = source
        if mode == 'cover':
            width, height = max_width, max_height
        elif mode == 'fit':
            if layout == 'grid':
                width, height = _fit(source, max_width, max_height)
            elif layout == 'horizontal':
                width, height = max(1, round(width * max_height / height)), max_height
            else:
                width, height = max_width, max(1, round(height * max_width / width))
        offset_x = int((max_width - width) * anchor)
        offset_y = int((max_height - height) * anchor)
        if layout == 'grid':
            if order == 'column':
                column, row = divmod(index, rows)
            else:
                row, column = divmod(index, columns)
            left = margin + column * (max_width + spacing) + offset_x
            top = margin + row * (max_height + spacing) + offset_y
        elif layout == 'vertical':
            left, top = margin + offset_x, cursor
            cursor += height + spacing
        else:
            left, top = cursor, margin + offset_y
            cursor += width + spacing
        tiles.append(Tile(path, source, version, left, top, width, height))
    canvas_width = 2 * margin + columns * max_width + (columns - 1) * spacing
    canvas_height = 2 * margin + rows * max_height + (rows - 1) * spacing
    if layout == 'horizontal':
        canvas_width = cursor - spacing + margin
    elif layout == 'vertical':
        canvas_height = cursor - spacing + margin
    check_dimensions(canvas_width, canvas_height, fmt=fmt)
    transparent = bool(opts.get('transparent'))
    if transparent and fmt not in {'png', 'tiff', 'webp'}:
        raise ValueError('透明背景请选择 PNG、TIFF 或 WebP 格式')
    fill = (0, 0, 0, 0) if transparent else (*rgb_color(opts.get('background')), 255)
    metadata = {'width': canvas_width, 'height': canvas_height, 'columns': columns, 'rows': rows,
                'count': len(files), 'direction': layout, 'sizeMode': mode, 'outputFormat': fmt}
    signature = hashlib.sha256(json.dumps([metadata, fill, anchor]).encode())
    for tile in tiles:
        signature.update(json.dumps([tile.revision, tile.left, tile.top, tile.width, tile.height]).encode())
    return tiles, fill, anchor, metadata, signature.hexdigest()


def concat_images(files, options, output_dir, fmt, save_image):
    if len(files) < 2:
        raise ValueError('拼接需要至少两张图片')
    fallback = generated_name(files[0].stem, '_concat', f'.{fmt}')
    name = output_name(options.get('outputName'), fallback, fmt)
    quality = number(options, 'quality', 90, 1, 100)
    tiles, fill, anchor, result, signature = _plan(files, options, fmt)
    dry_run = bool(options.get('dryRun'))
    if not dry_run and 'fingerprint' in options and signature != options['fingerprint']:
        raise ValueError('图片或排版已改变，请重新预览拼接效果')
    width, height = result['width'], result['height']
    scale = min(1, 1250 / max(width, height)) if dry_run else 1
    warnings = []
    canvas_size = max(1, round(width * scale)), max(1, round(height * scale))
    canvas = Image.new('RGBA', canvas_size, fill)
    try:
        # Decode just one source at a time. Coordinates are always computed
        # against the full-size plan, even for the scaled-down preview.
        for tile in iter_progress(tiles, '正在拼接图片'):
            with read_image(tile.path, mode='RGBA', expected=tile.revision) as (image, animated):
                if image.size != tile.source_size:
                    raise ValueError(f'图片尺寸发生变化，请重新选择：{tile.path.name}')
                if animated and FIRST_FRAME not in warnings:
                    warnings.append(FIRST_FRAME)
                x = min(canvas.width - 1, round(tile.left * scale))
                y = min(canvas.height - 1, round(tile.top * scale))
                size = (max(1, round((tile.left + tile.width) * scale) - x),
                        max(1, round((tile.top + tile.height) * scale) - y))
                if result['sizeMode'] == 'cover':
                    prepared = ImageOps.fit(image, size, method=Image.Resampling.LANCZOS, centering=(anchor, anchor))
                elif image.size != size:
                    prepared = image.resize(size, Image.Resampling.LANCZOS)
                else:
                    prepared = image
                canvas.alpha_composite(prepared, (x, y))
                if prepared is not image:
                    prepared.close()
        size = icon_size(width, height, fmt)
        if size != (width, height):
            warnings.append('图标按比例放入方形画布，如需保留拼接尺寸，请改用 PNG 或 JPEG')
        result.update(outputDir=str(output_dir), warnings=warnings, dryRun=dry_run, width=size[0], height=size[1])
        if dry_run:
            result.update(preview=png_data_url(icon_canvas(canvas, fmt)), fingerprint=signature)
        else:
            final = save_image(canvas, output_dir / name, fmt, quality)
            result['file'] = str(final)
        return result
    finally:
        canvas.close()
