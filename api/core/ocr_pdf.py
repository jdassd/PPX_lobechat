"""Read existing PDF text and map recognized lines back to unrotated page space."""
from __future__ import annotations

import fitz

from api.core.context import checkpoint
from api.core.ocr_review import normalized_box
from api.core.pdf_render import raster_pixmap


def existing_text(page):
    lines = []
    flags = fitz.TEXTFLAGS_DICT & ~fitz.TEXT_PRESERVE_IMAGES
    for block in page.get_text('dict', flags=flags, sort=True).get('blocks', []):
        for line in block.get('lines', []):
            text = ''.join(span.get('text', '') for span in line.get('spans', []))
            if text.strip():
                rect = fitz.Rect(line['bbox']) * page.rotation_matrix
                lines.append({'text': text, 'box': [[rect.x0, rect.y0], [rect.x1, rect.y1]],
                              'score': None, 'lowConfidence': False})
    if not lines:
        return None
    return {
        'page': page.number + 1, 'embedded': True, 'lines': lines, 'rotation': 0,
        'width': page.rect.width, 'height': page.rect.height,
    }


def recognize_page(page, dpi, options, recognize):
    from PIL import Image

    pixmap = raster_pixmap(page, dpi)
    with Image.frombytes('RGB', (pixmap.width, pixmap.height), pixmap.samples) as image:
        del pixmap
        lines, angle, dimensions = recognize(image, options)
    return {
        'page': page.number + 1, 'embedded': False, 'lines': lines, 'rotation': angle,
        'width': dimensions[0], 'height': dimensions[1],
    }


def _target(page, box, item):
    # PIL rotates counter-clockwise; PDF /Rotate is clockwise. Undo both transforms.
    angle = item['rotation']
    width, height = item['width'], item['height']
    if angle in (90, 270):
        width, height = height, width
    points = []
    for x, y in box:
        if angle == 90:
            x, y = width - y, x
        elif angle == 180:
            x, y = width - x, height - y
        elif angle == 270:
            x, y = y, height - x
        points.append((x * page.rect.width / width, y * page.rect.height / height))
    xs, ys = zip(*points, strict=False)
    rect = fitz.Rect(min(xs), min(ys), max(xs), max(ys)) & page.rect
    return rect * page.derotation_matrix, (page.rotation - angle) % 360


def insert_searchable(page, item):
    """A negative textbox result means no text was written. Retry before counting a failure."""
    shape = page.new_shape()
    written = skipped = 0
    for line in item['lines']:
        checkpoint()
        text = ' '.join(line['text'].splitlines()).strip()
        if not text:
            continue
        box = normalized_box(line.get('box'))
        if not box:
            skipped += 1
            continue
        try:
            rect, angle = _target(page, box, item)
            if rect.is_empty or rect.is_infinite:
                skipped += 1
                continue
            width, height = (rect.height, rect.width) if angle in (90, 270) else (rect.width, rect.height)
            length = fitz.get_text_length(text, fontname='china-s', fontsize=1)
            size = min(height * 0.75, width * 0.98 / max(length, 1))
            for _ in range(4):
                remaining = shape.insert_textbox(rect, text, fontsize=size, fontname='china-s', rotate=angle, render_mode=3)
                if remaining >= 0:
                    written += 1
                    break
                size *= 0.75
            else:
                skipped += 1
        except (TypeError, ValueError, OverflowError, RuntimeError):
            skipped += 1
    if written:
        shape.commit(overlay=True)
    return written, skipped
