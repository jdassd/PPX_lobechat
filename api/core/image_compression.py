"""Find a suitable JPEG / WebP encoding and report its measured size."""
from __future__ import annotations

import io
import math
import shutil

from PIL import Image

from api.core.context import checkpoint
from api.core.image_render import check_dimensions, frame_note, has_alpha, image_revision, number, read_image
from api.core.outputs import generated_name, write_output
from api.utils import format_bytes


def _encode(image, fmt, quality):
    checkpoint()
    buffer = io.BytesIO()
    if fmt == 'png':
        image.save(buffer, 'PNG', compress_level=9)
    elif fmt == 'webp':
        image.save(buffer, 'WEBP', quality=quality, method=4)
    else:
        image.save(buffer, 'JPEG', quality=quality, optimize=True)
    return buffer.getvalue()


def _quality_search(image, fmt, limit, low, high):
    """Return a tested candidate. Never estimate success from a quality value."""
    best = _encode(image, fmt, high)
    if fmt == 'png':
        return best, None
    if len(best) <= limit or low == high:
        return best, high
    smallest = _encode(image, fmt, low)
    if len(smallest) > limit:
        return (smallest, low) if len(smallest) <= len(best) else (best, high)
    best = smallest
    while high - low > 1:
        middle = (high + low) // 2
        encoded = _encode(image, fmt, middle)
        if len(encoded) <= limit:
            low, best = middle, encoded
        else:
            high = middle
    return best, low


def _target_encoding(image, fmt, limit, minimum, preferred, shrink):
    dimensions = image.size
    edge_limit = {'webp': 16383, 'jpg': 65500}.get(fmt)
    if shrink and edge_limit and max(dimensions) > edge_limit:
        factor = edge_limit / max(dimensions)
        dimensions = tuple(max(1, int(edge * factor)) for edge in dimensions)
    best = None
    # Always resample from the bounded original, never from a JPEG candidate.
    for _ in range(8):
        check_dimensions(*dimensions, fmt=fmt)
        candidate = image if dimensions == image.size else image.resize(dimensions, Image.Resampling.LANCZOS)
        try:
            data, quality = _quality_search(candidate, fmt, limit, minimum, preferred)
        finally:
            if candidate is not image:
                candidate.close()
        if best is None or len(data) < len(best[0]):
            best = (data, quality, dimensions)
        if len(data) <= limit or not shrink or dimensions == (1, 1):
            break
        factor = min(0.95, math.sqrt(limit / len(data)) * 0.96)
        dimensions = tuple(max(1, int(edge * factor)) for edge in dimensions)
    return best


def _can_reuse(path):
    """Avoid introducing artefacts when a still image already fits the budget."""
    formats = {'.jpg': 'JPEG', '.jpeg': 'JPEG', '.png': 'PNG', '.webp': 'WEBP'}
    expected = formats.get(path.suffix.lower())
    if not expected:
        return False
    with Image.open(path) as raw:
        return raw.format == expected and raw.getexif().get(274, 1) == 1


def _copy_original(path, dest, revision):
    def copy(target):
        shutil.copyfile(path, target)
        if image_revision(path) != revision:
            raise ValueError('原图在复制期间发生变化，请重新处理')

    return write_output(dest, copy)


def compress_image(path, output_dir, options, save_image):
    mode = options.get('mode') or 'quality'
    if mode not in {'quality', 'size'}:
        raise ValueError('请选择按质量或按目标体积压缩')
    preferred = number(options, 'quality', 80, 1, 100)
    target = None
    if mode == 'size':
        kb = number(options, 'targetSizeKB', None, 1, 1024 * 1024, integer=False)
        if not kb:
            raise ValueError('请填写目标大小（KB）')
        target = int(kb * 1024)
        minimum = number(options, 'minQuality', min(30, preferred), 1, 100)
        if minimum > preferred:
            raise ValueError('最低质量不能高于首选质量')
    revision = image_revision(path)
    original_bytes = path.stat().st_size
    with read_image(path, mode='auto', expected=revision) as (image, animated):
        width, height = image.size
        if options.get('resizeEnabled') is not False:
            max_width = number(options, 'maxWidth', 0, 0, 100000)
            max_height = number(options, 'maxHeight', 0, 0, 100000)
            if max_width or max_height:
                image.thumbnail((max_width or width, max_height or height), Image.Resampling.LANCZOS)
        alpha = has_alpha(image)
        scaled = False
        reuse = (target is not None and original_bytes <= target and not animated
                 and image.size == (width, height) and _can_reuse(path))
        if reuse:
            extension = path.suffix.lower()
            fmt = extension.lstrip('.')
            dimensions = image.size
            quality = None
            final = _copy_original(path, output_dir / generated_name(path.stem, '_compress', extension), revision)
        elif target is not None:
            Image.init()
            fmt = ('webp' if 'WEBP' in Image.SAVE else 'png') if alpha else 'jpg'
            data, quality, dimensions = _target_encoding(
                image, fmt, target, minimum, preferred, bool(options.get('allowDownscale')),
            )
            scaled = dimensions != image.size
            dest = output_dir / generated_name(path.stem, '_compress', f'.{fmt}')
            final = write_output(dest, lambda temporary: temporary.write_bytes(data))
        else:
            extension = path.suffix.lower()
            if extension not in {'.jpg', '.jpeg', '.png', '.webp'}:
                extension = '.png' if alpha else '.jpg'
            fmt = extension.lstrip('.')
            dimensions = image.size
            quality = None if fmt == 'png' else preferred
            final = save_image(image, output_dir / generated_name(path.stem, '_compress', extension), fmt, preferred)
        output_bytes = final.stat().st_size
        met = target is None or output_bytes <= target
        size_label = f'{width}×{height}'
        if dimensions != (width, height):
            size_label += f' → {dimensions[0]}×{dimensions[1]}'
        notes = [frame_note(animated)]
        if reuse:
            notes.append('原图已达标，原样另存并保留原有元数据')
        elif target and fmt == 'png':
            notes.append('当前环境不能编码 WebP，已用 PNG 保留透明')
        if scaled:
            notes.append('已按目标体积等比缩小')
        if not met:
            notes.append('未达到目标，已保留本次尝试中体积最小的副本')
        elif output_bytes > original_bytes:
            notes.append('副本比原图大')
        return {
            'source': str(path), 'output': str(final), 'dimensions': size_label,
            'originalSize': format_bytes(original_bytes), 'compressedSize': format_bytes(output_bytes),
            'originalBytes': original_bytes, 'outputBytes': output_bytes,
            'width': dimensions[0], 'height': dimensions[1], 'quality': quality,
            'outputFormat': fmt, 'copiedOriginal': reuse, 'targetMet': met, 'targetBytes': target, 'downscaled': scaled,
            'alphaPreserved': alpha and fmt in {'png', 'webp'},
            'note': '。'.join(filter(None, notes)),
        }
