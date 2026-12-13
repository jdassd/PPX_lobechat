"""Raster input, orientation, geometry and naming shared by local image tools."""
from __future__ import annotations

import base64
import hashlib
import io
import json
import math
from contextlib import contextmanager
from pathlib import Path

from PIL import Image, ImageColor, ImageOps

from api.core.context import checkpoint
from api.core.file_batch import file_version
from api.core.file_rename import validate_leaf

MAX_PIXELS = 100_000_000
FIRST_FRAME = '动图或多页图片仅处理首帧，原文件保留'
_STALE = '图片已变化，请重新加载预览后再处理'
_MULTI_FRAME = '图片含动画或多帧，本机静态转换会丢失帧或页面，请改用支持多帧的工具'


def number(options, name, default, minimum, maximum, *, integer=True):
    value = options.get(name)
    if value in (None, ''):
        return default
    try:
        amount = float(value)
    except (ValueError, TypeError, OverflowError) as exc:
        raise ValueError(f'{name} 需要填写数字') from exc
    if not math.isfinite(amount) or not minimum <= amount <= maximum or (integer and not amount.is_integer()):
        kind = '整数' if integer else '数值'
        raise ValueError(f'{name} 需要填写 {minimum} 至 {maximum} 之间的{kind}')
    return int(amount) if integer else amount


def check_dimensions(width, height, *, fmt=None):
    if width < 1 or height < 1:
        raise ValueError('图片宽度和高度必须大于零')
    if width * height > MAX_PIXELS:
        raise ValueError(f'画布为 {width} × {height} 像素，超过 1 亿像素，请缩小尺寸或减少图片')
    if fmt in {'jpg', 'jpeg'} and max(width, height) > 65500:
        raise ValueError('JPEG 单边不能超过 65500 像素，请缩小画布或改用 PNG')
    if fmt == 'webp' and max(width, height) > 16383:
        raise ValueError('WebP 单边不能超过 16383 像素，请缩小画布或改用 PNG')


def image_revision(path):
    data = [str(path.resolve()), file_version(path.stat())]
    return hashlib.sha256(json.dumps(data).encode('ascii')).hexdigest()


def image_profile(path):
    """Get display dimensions from headers without retaining decoded pixels."""
    checkpoint()
    version = image_revision(path)
    with Image.open(path) as image:
        width, height = image.size
        if image.getexif().get(274, 1) in {5, 6, 7, 8}:
            width, height = height, width
    return (width, height), version


def gray8(image: Image.Image) -> Image.Image:
    # Pillow 10.4 clips 16-bit values above 255 when converting directly to RGB.
    # Use the full range and preserve a transparent sample before quantization.
    with image.convert('I') as pixels:
        gray = pixels.point([(sample + 128) // 257 for sample in range(65536)], 'L')
        gray.info.pop('transparency', None)
        key = image.info.get('transparency')
        if isinstance(key, int) and 0 <= key < 65536:
            mask = bytearray([255]) * 65536
            mask[key] = 0
            with pixels.point(mask, 'L') as alpha:
                gray.putalpha(alpha)
        return gray


def has_alpha(image):
    return 'A' in image.getbands() or 'transparency' in image.info


def rgb_color(value):
    try:
        return ImageColor.getcolor(str(value or '#ffffff'), 'RGB')
    except (ValueError, TypeError) as exc:
        raise ValueError('颜色格式无效，请选择有效颜色') from exc


def opaque_rgb(image, background=(255, 255, 255)):
    """Composite, rather than dropping alpha and leaking invisible RGB values."""
    if not has_alpha(image):
        return image if image.mode == 'RGB' else image.convert('RGB')
    base = Image.new('RGB', image.size, background)
    rgba = image if image.mode == 'RGBA' else image.convert('RGBA')
    base.paste(rgba, mask=rgba.getchannel('A'))
    return base


def rotate_quarter(image, clockwise):
    rotation = {
        90: Image.Transpose.ROTATE_270,
        180: Image.Transpose.ROTATE_180,
        270: Image.Transpose.ROTATE_90,
    }.get(clockwise)
    if clockwise == 0:
        return image
    if rotation is None:
        raise ValueError('旋转角度应为 0、90、180 或 270 度')
    return image.transpose(rotation)


def _check_static_container(path, fmt):
    if fmt not in ('WEBP', 'ICO', 'JPEG2000'):
        return
    with Path(path).open('rb') as stream:
        header = stream.read(24)
    # Pillow can decode the first codestream in a JPX file as a still JP2.
    if fmt == 'JPEG2000' and not header.startswith(b'\xffO\xffQ') and header[16:24] != b'ftypjp2 ':
        raise ValueError('本机仅转换单图 JP2 或 JPEG 2000 原始码流，不支持多图容器')
    # A legacy libwebp build may report just one frame even for animated WebP.
    if fmt == 'WEBP' and len(header) >= 21 and header[8:16] == b'WEBPVP8X' and header[20] & 0x02:
        raise ValueError(_MULTI_FRAME)
    # The ICO directory can hold several bit depths even at the same size.
    if fmt == 'ICO' and header[:4] == b'\x00\x00\x01\x00' and int.from_bytes(header[4:6], 'little') > 1:
        raise ValueError('图标含多张图片，请先选取需要的单个尺寸和色深再转换')


@contextmanager
def read_image(path, *, rotation=0, mode=None, expected=None, decode_limit=None, static_format=None):
    """Yield a detached first frame oriented as shown in the preview."""
    checkpoint()
    if expected and image_revision(path) != expected:
        raise ValueError(_STALE)
    if static_format:
        _check_static_container(path, static_format)
    with Image.open(path, formats=[static_format] if static_format else None) as raw:
        animated = bool(getattr(raw, 'is_animated', False))
        if static_format:
            apng = raw.format == 'PNG' and raw.get_format_mimetype() == 'image/apng'
            if animated or apng or getattr(raw, 'n_frames', 1) != 1:
                raise ValueError(_MULTI_FRAME)
        raw.seek(0)
        # JPEG decoders can discard excess resolution before allocating pixels.
        # The reduction is only used when the caller explicitly wants a thumbnail.
        if decode_limit and raw.format == 'JPEG':
            limits = decode_limit[::-1] if raw.getexif().get(274, 1) in {5, 6, 7, 8} else decode_limit
            raw.draft(None, limits)
        check_dimensions(*raw.size)
        image = ImageOps.exif_transpose(raw)
        if image is not raw:
            raw.close()
    try:
        checkpoint()
        if expected and image_revision(path) != expected:
            raise ValueError(_STALE)
        if mode in ('auto', 'RGB', 'RGBA') and image.mode.startswith('I;16'):
            converted = gray8(image)
            image.close()
            image = converted
        if mode == 'auto':
            mode = 'RGBA' if has_alpha(image) else 'RGB'
        if mode and mode != image.mode:
            converted = image.convert(mode)
            image.close()
            image = converted
        if rotation:
            rotated = rotate_quarter(image, rotation)
            image.close()
            image = rotated
        yield image, animated
    finally:
        image.close()


def icon_size(width, height, fmt):
    if fmt == 'ico':
        side = min(max(width, height), 256)
        return side, side
    if fmt == 'icns':
        return 1024, 1024
    return width, height


def icon_canvas(image, fmt):
    size = icon_size(*image.size, fmt)
    if image.size == size:
        return image
    return ImageOps.pad(image.convert('RGBA'), size, Image.Resampling.LANCZOS, color=(0, 0, 0, 0))


def png_data_url(image):
    buffer = io.BytesIO()
    image.save(buffer, format='PNG')
    return 'data:image/png;base64,' + base64.b64encode(buffer.getvalue()).decode('ascii')


def output_name(supplied, fallback, extension):
    """Never let a typed filename change the selected destination folder."""
    name = str(supplied or '').strip() or fallback
    extension = '.' + extension.lower().lstrip('.')
    if name.lower().endswith(extension):
        return validate_leaf(name)
    if extension != '.pdf':
        current = Path(name).suffix
        if current.lower() in {'.jpg', '.jpeg', '.bmp', '.png', '.webp', '.tiff', '.tif', '.gif', '.avif'}:
            name = name[:-len(current)]
    return validate_leaf(name + extension)


def frame_note(animated):
    return FIRST_FRAME if animated else ''
