"""Coordinates, page selection and validated reviewed lines for local OCR."""
from __future__ import annotations

import base64
import math
import re
from io import BytesIO
from pathlib import Path

from api.core.context import checkpoint
from api.core.outputs import generated_name
from api.core.pdf_render import check_source, open_document

IMAGE_TYPES = ('.png', '.jpg', '.jpeg', '.webp', '.bmp', '.tif', '.tiff')
ANGLES = (0, 90, 180, 270)


def threshold(options):
    value = options.get('confidenceThreshold')
    value = 0.8 if value is None else float(value)
    if not math.isfinite(value):
        raise ValueError('低置信度提醒阈值必须是有限数值')
    return max(0.0, min(1.0, value))


def rotation(raw):
    value = float(raw or 0)
    if not math.isfinite(value) or not value.is_integer():
        raise ValueError('方向校正角度必须是整数')
    # Older workflows accepted signed angles and full turns.
    return int(value) % 360


def searchable_coordinates(item, source_width, source_height):
    """Undo any extra deskew angle before using the PDF writer's quarter turns."""
    angle = item['rotation']
    if angle in ANGLES:
        return item
    nearest = ((angle + 45) // 90 * 90) % 360
    if nearest in (90, 270):
        source_width, source_height = source_height, source_width
    radians = math.radians(angle - nearest)
    cosine, sine = math.cos(radians), math.sin(radians)

    def remap(point):
        # PIL expands the raster around its centre. Image coordinates grow
        # downward, so undoing a counterclockwise rotation uses this matrix.
        x, y = point[0] - item['width'] / 2, point[1] - item['height'] / 2
        return [source_width / 2 + cosine * x - sine * y, source_height / 2 + sine * x + cosine * y]

    lines = []
    for line in item['lines']:
        box = line.get('box')
        lines.append({**line, 'box': [remap(point) for point in box]} if box else line)
    return {**item, 'width': source_width, 'height': source_height, 'rotation': nearest, 'lines': lines}


def parse_pages(spec, total):
    """One-based inclusive user ranges, zero-based unique pages in requested order."""
    if not str(spec or '').strip():
        return list(range(total))
    selected = {}
    for part in re.split(r'[,，、;；]', str(spec)):
        if not part.strip():
            continue
        match = re.fullmatch(r'(\d+)(?:\s*[-–—~～至]\s*(\d+))?', part.strip())
        if not match:
            raise ValueError('页码格式不正确，请按 1-3,5 填写')
        start, end = int(match[1]), int(match[2] or match[1])
        if not (1 <= start <= total and 1 <= end <= total):
            raise ValueError(f'页码“{part}”超出范围（共 {total} 页）')
        for page in range(min(start, end) - 1, max(start, end)):
            selected[page] = None
    if not selected:
        raise ValueError('未选择有效页码')
    return list(selected)


def output_path(source, options, marker, extension, suffix=''):
    directory = Path(str(options['outputDir'])).expanduser() if options.get('outputDir') else source.parent
    name = str(options.get('outputName') or '').strip()
    if name and (name in {'.', '..'} or re.search(r'[<>:"/\\|?*\x00-\x1f]', name)):
        raise ValueError('输出名称仅填写文件名，不能包含路径或特殊字符')
    if name and Path(name).suffix.lower() in {'.pdf', '.txt', '.xlsx', '.csv', '.json'}:
        name = Path(name).stem
    base = name.rstrip('. ')
    filename = f'{base}{suffix}{extension}' if base else generated_name(source.stem, f'_{marker}{suffix}', extension)
    return directory / filename


def normalized_box(box):
    if hasattr(box, 'tolist'):
        box = box.tolist()
    if not isinstance(box, (tuple, list)) or not 2 <= len(box) <= 16:
        return None
    try:
        points = [[float(point[0]), float(point[1])] for point in box]
        if all(math.isfinite(value) for point in points for value in point):
            return points
    except (TypeError, IndexError, KeyError, ValueError, OverflowError):
        pass
    return None


def score_of(raw):
    try:
        score = float(raw)
    except (TypeError, ValueError, OverflowError):
        return 0.0
    return min(1, max(0, score)) if math.isfinite(score) else 0.0


def reviewed_pages(options, pages):
    raw = options.get('reviewedPages')
    if raw is None:
        return None
    if not options.get('sourceVersion'):
        raise ValueError('请重新识别源文件后再导出校对结果')
    if not isinstance(raw, list) or len(raw) != len(pages):
        raise ValueError('所选页与校对结果不一致，请重新识别')
    cutoff = threshold(options)
    reviewed = []
    for page, index in zip(raw, pages, strict=False):
        checkpoint()
        if not isinstance(page, dict) or page.get('page') != index + 1 or not isinstance(page.get('lines'), list):
            raise ValueError('校对结果缺少页面或文字行，请重新识别')
        if page.get('embedded'):
            if not options.get('reuseTextLayer'):
                raise ValueError('原有文字层的处理方式已改变，请重新识别')
            reviewed.append({'page': index + 1, 'embedded': True})
            continue
        width, height = int(page.get('width') or 0), int(page.get('height') or 0)
        if width <= 0 or height <= 0:
            raise ValueError('缺少页面尺寸，请重新识别')
        lines = []
        for line in page['lines']:
            if not isinstance(line, dict) or not isinstance(line.get('text'), str) or '\x00' in line['text']:
                raise ValueError('校对内容必须为有效文本')
            text = line['text']
            if not text.strip():
                continue
            score = score_of(line.get('score'))
            lines.append({
                'box': normalized_box(line.get('box')), 'text': text, 'score': score,
                'lowConfidence': score < cutoff, 'reviewed': bool(line.get('reviewed')),
            })
        reviewed.append({
            'page': index + 1, 'lines': lines, 'rotation': rotation(page.get('rotation')),
            'width': width, 'height': height, 'embedded': False,
        })
    return reviewed


def preview_image(source, options):
    """Return one small oriented image only. It is never included in task history."""
    import fitz
    from PIL import Image, ImageOps

    expected = check_source(source, options.get('sourceVersion'))
    number = int(options.get('page') or 1)
    angle = rotation(options.get('rotation'))
    if source.suffix.lower() == '.pdf':
        # This small visual reference does not extract text or run recognition.
        with open_document(source, options.get('password')) as document:
            if not 1 <= number <= len(document):
                raise ValueError('预览页码超出范围')
            page = document[number - 1]
            scale = min(3, 1800 / max(1, page.rect.width, page.rect.height))
            pixmap = page.get_pixmap(matrix=fitz.Matrix(scale, scale), colorspace=fitz.csRGB, alpha=False)
            image = Image.frombytes('RGB', (pixmap.width, pixmap.height), pixmap.samples)
            del pixmap
    else:
        with Image.open(source) as original:
            original.thumbnail((1800, 1800), Image.Resampling.LANCZOS)
            image = ImageOps.exif_transpose(original)
    with image, BytesIO() as buffer:
        with display_rgb(image) as rgb:
            rotated = rgb.rotate(angle, expand=True) if angle else rgb
            try:
                rotated.save(buffer, format='JPEG', quality=87)
            finally:
                if rotated is not rgb:
                    rotated.close()
        data = base64.b64encode(buffer.getvalue()).decode('ascii')
    check_source(source, expected)
    return {'preview': 'data:image/jpeg;base64,' + data, 'sourceVersion': expected, 'page': number}


def display_rgb(image):
    from PIL import Image

    if 'A' in image.getbands() or 'transparency' in image.info:
        with image.convert('RGBA') as rgba:
            rgb = Image.new('RGB', rgba.size, 'white')
            rgb.paste(rgba, mask=rgba.getchannel('A'))
            return rgb
    return image.convert('RGB')
