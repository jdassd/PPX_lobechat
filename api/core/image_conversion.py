"""Shared Pillow encoders and single-file conversions for the conversion center."""
from __future__ import annotations

from pathlib import Path

from PIL import Image, UnidentifiedImageError, features

from api.core.context import checkpoint
from api.core.image_render import (
    check_dimensions,
    gray8,
    has_alpha,
    icon_canvas,
    image_revision,
    number,
    opaque_rgb,
    read_image,
    rgb_color,
)
from api.core.outputs import generated_name, write_output

FORMAT_SPECS = {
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
_ALIASES = {ext[1:]: key for key, spec in FORMAT_SPECS.items() for ext in spec['extensions']}
_CODECS = {'jpg': 'jpg', 'png': 'zlib', 'webp': 'webp', 'jp2': 'jpg_2000'}

# A still image must have a verifiable single frame. JPX/ICNS can contain
# multiple images even when the decoder reports only the first one.
_STATIC_INPUTS = (
    'jpg', 'jpeg', 'jpe', 'jfif', 'png', 'webp', 'bmp', 'tif', 'tiff', 'gif',
    'tga', 'ico', 'avif', 'qoi', 'jp2', 'j2k', 'j2c', 'jpc',
)
_STATIC_TARGETS = ('png', 'jpg', 'webp', 'bmp')


def normalize_format(fmt: str | None) -> str:
    value = str(fmt or 'png').lower().lstrip('.')
    return _ALIASES.get(value, value)


def supported_formats(*, include_svg: bool = True, save_only: bool = True) -> list[str]:
    Image.init()
    registry = Image.SAVE if save_only else Image.OPEN
    # Some Pillow plugins register even when their native codec is missing.
    return [
        key for key, spec in FORMAT_SPECS.items()
        if (key == 'svg' and include_svg and save_only)
        or (spec['pil'] in registry and (key not in _CODECS or features.check(_CODECS[key])))
    ]


def save_image(image: Image.Image, dest: Path, fmt: str, quality: int | None = None,
               dpi: int | None = None, *, webp_lossless: bool = False,
               background: tuple[int, int, int] = (255, 255, 255)) -> Path:
    """Publish a new image, keeping ownership of the original with the caller."""
    checkpoint()
    fmt = normalize_format(fmt)
    spec = FORMAT_SPECS.get(fmt)
    if not spec:
        raise ValueError(f'不支持的目标格式：{fmt}')
    pil_format = spec['pil']
    if not pil_format:
        raise ValueError(f'格式 {fmt} 需要使用专用导出逻辑')
    check_dimensions(*image.size, fmt=fmt)
    original = image
    save_kwargs = {}
    try:
        if fmt in {'jpg', 'bmp', 'ppm', 'jp2'}:
            image = opaque_rgb(image, background)
        elif fmt in {'ico', 'icns'}:
            image = icon_canvas(image.convert('RGBA') if image.mode != 'RGBA' else image, fmt)
            if fmt == 'ico':
                sizes = [size for size in (16, 24, 32, 48, 64, 128) if size < image.width]
                save_kwargs['sizes'] = [(edge, edge) for edge in sizes] + [image.size]
        elif fmt == 'webp' and image.mode != 'RGBA' and has_alpha(image):
            # RGB PNGs may carry a transparent colour without an alpha band.
            image = image.convert('RGBA')
        elif image.mode not in {'RGB', 'RGBA'}:
            preserve = fmt == 'tiff' or (fmt == 'png' and image.mode in {'1', 'L', 'LA', 'P', 'I;16', 'I;16B'})
            if not preserve:
                image = image.convert('RGBA' if has_alpha(image) else 'RGB')
        if fmt == 'jpg':
            save_kwargs['optimize'] = True
        if fmt == 'webp' and webp_lossless:
            # Preserve even the hidden RGB of transparent pixels. In lossless
            # mode the quality knob only controls encoding effort.
            save_kwargs.update(lossless=True, exact=True)
        elif fmt in {'jpg', 'webp', 'avif'} and quality:
            save_kwargs['quality'] = max(1, min(int(quality), 100))
        if fmt == 'png':
            save_kwargs['compress_level'] = 9 if quality else 6
        if dpi and fmt in {'jpg', 'png', 'tiff'}:
            save_kwargs['dpi'] = (dpi, dpi)
        return write_output(dest, lambda target: image.save(target, pil_format, **save_kwargs))
    finally:
        if image is not original:
            image.close()


def _target(value: str) -> str:
    value = str(value or '').strip().lower().lstrip('.')
    return 'jpg' if value == 'jpeg' else value


def is_static_conversion(source_ext: str, target: str) -> bool:
    """Recognize saved conversion choices even on a machine missing a codec."""
    extension = str(source_ext or '').strip().lower().lstrip('.')
    fmt = _target(target)
    return extension in _STATIC_INPUTS and fmt in _STATIC_TARGETS and normalize_format(extension) != fmt


def native_image_targets() -> dict[str, list[str]]:
    readable = set(supported_formats(save_only=False))
    writable = set(supported_formats(include_svg=False))
    result = {}
    for extension in _STATIC_INPUTS:
        if normalize_format(extension) not in readable:
            continue
        targets = [fmt for fmt in _STATIC_TARGETS if fmt in writable and is_static_conversion(extension, fmt)]
        if targets:
            result[extension] = targets
    return result


def _encoding(fmt: str, options: dict) -> tuple[dict, str]:
    lossless = fmt == 'webp' and options.get('staticWebpLossless') is True
    lossy = fmt == 'jpg' or (fmt == 'webp' and not lossless)
    quality = number(options, 'staticImageQuality', 90, 1, 100) if lossy else 90
    background = rgb_color(options.get('staticImageBackground') if fmt in {'jpg', 'bmp'} else None)
    label = f'质量 {quality}' if lossy else '无损编码' if lossless or fmt == 'png' else '24 位 RGB'
    return {'quality': quality, 'webp_lossless': lossless, 'background': background}, label


def convert_image(source: Path, output_dir: Path, target: str, *, options: dict | None = None) -> dict:
    """Convert one static file. The parent operation owns progress and retries."""
    checkpoint()
    extension = source.suffix.lower().lstrip('.')
    fmt = _target(target)
    if not is_static_conversion(extension, fmt):
        raise ValueError('本机静态图片转换需选择与原格式不同的 PNG、JPG、WebP 或 BMP')
    source_format = normalize_format(extension)
    if source_format not in supported_formats(save_only=False):
        raise ValueError(f'本机缺少 {extension.upper()} 图片解码器')
    if fmt not in supported_formats(include_svg=False):
        raise ValueError(f'本机缺少 {fmt.upper()} 图片编码器')

    settings, encoding = _encoding(fmt, options or {})
    revision = image_revision(source)
    try:
        with read_image(source, expected=revision, static_format=FORMAT_SPECS[source_format]['pil']) as (image, _):
            warnings = []
            if image.mode in {'I', 'F'}:
                raise ValueError('32 位整数或浮点图片需先指定灰度范围，请先转换为普通图片')
            if fmt in {'jpg', 'bmp'} and has_alpha(image):
                color = '#{:02X}{:02X}{:02X}'.format(*settings['background'])
                warnings.append(f'{fmt.upper()} 不支持透明，已使用 {color} 背景合成。')
            dest = output_dir / generated_name(source.stem, '', '.' + fmt)
            if image.mode.startswith('I;16') and fmt != 'png':
                warnings.append('已将 16 位灰度按完整范围转换为 8 位。')
                with gray8(image) as gray:
                    final = save_image(gray, dest, fmt, **settings)
            else:
                final = save_image(image, dest, fmt, **settings)
            return {'outputs': [{
                'path': str(final), 'fileName': final.name, 'engine': 'PPX',
                'imageEncoding': encoding, 'warnings': warnings, 'width': image.width, 'height': image.height,
            }]}
    except UnidentifiedImageError as exc:
        raise ValueError('图片无法解码，请核对文件内容和扩展名是否一致') from exc
