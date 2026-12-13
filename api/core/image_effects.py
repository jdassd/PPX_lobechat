"""Watermark compositing and explicit rotation conventions."""
from __future__ import annotations

import math

from PIL import Image, ImageDraw, ImageOps

from api.core.context import checkpoint
from api.core.image_render import check_dimensions, number, read_image, rgb_color, rotate_quarter
from api.utils import ensure_file_path

_ANCHORS = {'top-left', 'top-center', 'top-right', 'center-left', 'center',
            'center-right', 'bottom-left', 'bottom-center', 'bottom-right'}


def _text_stamp(options, width, font_resolver):
    text = str(options.get('text') or '').strip()
    if not text:
        raise ValueError('请输入文字水印内容')
    font_size = number(options, 'fontSize', 32, 8, 2048)
    percent = number(options, 'textScalePercent', 0, 0, 100, integer=False)
    font_path = options.get('fontPath')
    if isinstance(font_path, dict):
        font_path = font_path.get('path')
    font = font_resolver(font_size, font_path)
    measure = ImageDraw.Draw(Image.new('L', (1, 1)))
    bbox = measure.multiline_textbbox((0, 0), text, font=font)
    if percent:
        target_width = max(1, round(width * percent / 100))
        font_size = min(2048, max(8, round(font_size * target_width / max(1, bbox[2] - bbox[0]))))
        font = font_resolver(font_size, font_path)
        bbox = measure.multiline_textbbox((0, 0), text, font=font)
    left, top, right, bottom = bbox
    check_dimensions(right - left, bottom - top)
    stamp = Image.new('RGBA', (right - left, bottom - top), (0, 0, 0, 0))
    # Font bearings and descenders need the origin offset, even for a single line.
    ImageDraw.Draw(stamp).multiline_text((-left, -top), text, font=font,
                                        fill=(*rgb_color(options.get('color')), 255))
    if percent and target_width != stamp.width:
        size = target_width, max(1, round(stamp.height * target_width / stamp.width))
        check_dimensions(*size)
        stamp = stamp.resize(size, Image.Resampling.LANCZOS)
    return stamp


def _logo_stamp(options, size):
    if not options.get('watermarkImage'):
        raise ValueError('请选择水印图片')
    path = ensure_file_path(options['watermarkImage'])
    percent = number(options, 'scalePercent', None, 1, 100, integer=False)
    if percent is None:
        percent = number(options, 'scale', 30, 1, 100, integer=False)
    with read_image(path, mode='RGBA') as (logo, _):
        ratio = min(size[0] * percent / 100 / logo.width, size[1] / logo.height)
        target_size = tuple(max(1, round(edge * ratio)) for edge in logo.size)
        return logo.resize(target_size, Image.Resampling.LANCZOS)


def _tile(image, stamp, spacing):
    # Repeat a row by doubling its width. A small logo with zero spacing
    # otherwise needs millions of independent composites on a large photo.
    x = min(spacing // 2, (image.width - stamp.width) // 2)
    y = min(spacing // 2, (image.height - stamp.height) // 2)
    row = Image.new('RGBA', (image.width, stamp.height), (0, 0, 0, 0))
    row.paste(stamp, (x, 0))
    width = stamp.width + spacing
    while width < row.width:
        checkpoint()
        row.paste(row.crop((0, 0, min(width, row.width - width), row.height)), (width, 0))
        width *= 2
    for offset in range(y, image.height, stamp.height + spacing):
        checkpoint()
        image.alpha_composite(row, (0, offset))


def apply_watermark(base, options, font_resolver):
    kind = str(options.get('watermarkType') or 'text').lower()
    if kind == 'image':
        stamp = _logo_stamp(options, base.size)
    elif kind == 'text':
        stamp = _text_stamp(options, base.width, font_resolver)
    else:
        raise ValueError('请选择文字或图片水印')
    opacity = number(options, 'opacity', 60, 1, 100, integer=False)
    rotation = number(options, 'rotation', 0, -180, 180, integer=False)
    if rotation:
        # A long, thin line rotated 45 degrees can require a huge square even
        # when the source mask itself is small. Fit before allocating it.
        sine = abs(math.sin(math.radians(rotation)))
        cosine = abs(math.cos(math.radians(rotation)))
        width = stamp.width * cosine + stamp.height * sine
        height = stamp.width * sine + stamp.height * cosine
        scale = min(1, base.width / width, base.height / height)
        if scale < 1:
            size = tuple(max(1, round(edge * scale)) for edge in stamp.size)
            stamp = stamp.resize(size, Image.Resampling.LANCZOS)
        check_dimensions(math.ceil(width * scale) + 2, math.ceil(height * scale) + 2)
        stamp = stamp.rotate(rotation, expand=True, resample=Image.Resampling.BICUBIC,
                             fillcolor=(0, 0, 0, 0))
    stamp.thumbnail(base.size, Image.Resampling.LANCZOS)
    # Apply opacity to the alpha channel once. A masked paste followed by an
    # alpha composite would multiply the opacity twice.
    alpha = stamp.getchannel('A').point(lambda value: round(value * opacity / 100))
    if not alpha.getbbox():
        raise ValueError('水印内容完全透明，请检查水印图或字号')
    stamp.putalpha(alpha)
    if options.get('tile'):
        spacing = number(options, 'tileSpacing', 80, 0, 2000)
        _tile(base, stamp, spacing)
    else:
        anchor = str(options.get('position') or 'bottom-right').lower()
        if anchor not in _ANCHORS:
            raise ValueError('请选择有效的水印位置')
        free_x, free_y = base.width - stamp.width, base.height - stamp.height
        inset_x = min(free_x, number(options, 'insetX', 24, 0, 100000))
        inset_y = min(free_y, number(options, 'insetY', 24, 0, 100000))
        x = inset_x if 'left' in anchor else free_x - inset_x if 'right' in anchor else free_x // 2
        y = inset_y if 'top' in anchor else free_y - inset_y if 'bottom' in anchor else free_y // 2
        base.alpha_composite(stamp, (x, y))
    return stamp.size


def rotate_image(image, options):
    operation = str(options.get('operation') or 'rotate90').lower()
    presets = {'rotate90': 90, 'rotate180': 180, 'rotate270': 270}
    if operation in presets:
        return rotate_quarter(image, presets[operation])
    if operation == 'mirror':
        return ImageOps.mirror(image)
    if operation == 'flip':
        return ImageOps.flip(image)
    if operation != 'custom':
        raise ValueError('请选择旋转或翻转方式')
    # Custom angles historically use Pillow's positive-counterclockwise convention.
    angle = number(options, 'angle', 0, -360, 360, integer=False)
    if angle % 90 == 0:
        result = rotate_quarter(image, -int(angle) % 360)
    else:
        sine, cosine = abs(math.sin(math.radians(angle))), abs(math.cos(math.radians(angle)))
        check_dimensions(math.ceil(image.width * cosine + image.height * sine) + 1,
                         math.ceil(image.width * sine + image.height * cosine) + 1)
        background = options.get('background')
        fill = (*rgb_color(background), 255) if background else (0, 0, 0, 0)
        source = image if image.mode == 'RGBA' else image.convert('RGBA')
        result = source.rotate(angle, expand=True, resample=Image.Resampling.BICUBIC, fillcolor=fill)
    if options.get('flipHorizontal'):
        result = ImageOps.mirror(result)
    if options.get('flipVertical'):
        result = ImageOps.flip(result)
    return result
