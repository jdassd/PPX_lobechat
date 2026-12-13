"""Draw type on the actual arc and colour the final coverage mask once."""
from __future__ import annotations

from bisect import bisect_left
from math import atan2, cos, degrees, hypot, pi, radians, sin, sqrt, tan
from random import Random

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont

from api.core.context import checkpoint
from api.core.image_render import FIRST_FRAME, check_dimensions, opaque_rgb, read_image

_BRACKETS = '（）【】《》「」『』'


def is_cjk(char):
    code = ord(char)
    return (
        char in '·…—～' or 0x3000 <= code <= 0x9FFF or
        0xF900 <= code <= 0xFAFF or 0xFF00 <= code <= 0xFFEF or
        0x20000 <= code <= 0x323AF
    )


def _arc(rx, ry, span, count, sign):
    """Place centres an equal distance apart along the ellipse, including its ends."""
    start = -radians(span) / 2
    step = radians(span) / 360
    distances = [0.0]
    x, y = rx * sin(start), ry * cos(start)
    for index in range(1, 361):
        angle = start + step * index
        nx, ny = rx * sin(angle), ry * cos(angle)
        distances.append(distances[-1] + hypot(nx - x, ny - y))
        x, y = nx, ny
    spacing = distances[-1] / count
    positions = []
    for index in range(count):
        distance = (index + 0.5) * spacing
        right = bisect_left(distances, distance)
        previous = distances[right - 1]
        fraction = (distance - previous) / (distances[right] - previous)
        angle = start + (right - 1 + fraction) * step
        rotation = degrees(atan2(sign * ry * sin(angle), rx * cos(angle)))
        positions.append((rx * sin(angle), sign * ry * cos(angle), rotation))
    return spacing, positions


class SealRenderer:
    def __init__(self, config):
        self.cfg = config
        self.fonts = {}
        self.warnings = []
        base = (config['outer_radius'] + config['edge']) * 2
        width = config['output_width'] or base
        self.ratio = config['ellipse_ratio'] if config['template'] == 'ellipse' else 1
        self.size = width, int(width * self.ratio + 0.5)
        # Keep both small previews and large exports within a 4096 px working canvas.
        supersample = min(4, 4096 // width)
        self.scale = supersample * width / base
        self.mask = Image.new('L', tuple(edge * supersample for edge in self.size), 0)
        self.cx = (self.mask.width - 1) / 2
        self.cy = (self.mask.height - 1) / 2
        self.rx = config['outer_radius'] * self.scale
        self.ry = self.rx * self.ratio
        self.border = max(1, round(config['border'] * self.scale))
        self.inset = min(self.border * 2, self.ry * 0.40)
        if self.inset < self.border:
            raise ValueError('描边相对外环过粗，请减小描边或增大外环')

    def _warn(self, message):
        if message not in self.warnings:
            self.warnings.append(message)

    def _font(self, char, size):
        path = self.cfg['font_chinese' if is_cjk(char) else 'font_latin']
        key = path, size
        if key not in self.fonts:
            try:
                self.fonts[key] = ImageFont.truetype(path, size)
            except OSError as exc:
                raise ValueError(f'无法载入字体，请更换本地字体文件：{path}') from exc
        return self.fonts[key]

    def _draw_outline(self):
        draw = ImageDraw.Draw(self.mask)
        draw.ellipse((self.cx - self.rx, self.cy - self.ry, self.cx + self.rx, self.cy + self.ry),
                     outline=255, width=self.border)
        if not self.cfg['star_enabled']:
            return
        requested = self.cfg['star_radius'] * self.scale * self.ratio
        radius = min(requested, self.ry - self.inset)
        if radius < requested:
            self._warn('五角星已缩小至外环内侧')
        # The star remains regular on both circular and elliptical templates.
        inner = radius * sin(pi / 10) / cos(pi / 5)
        points = []
        for index in range(10):
            angle = index * pi / 5
            length = inner if index % 2 else radius
            points.append((self.cx + length * sin(angle), self.cy - length * cos(angle)))
        draw.polygon(points, fill=255)

    def _positions(self, line, height, count):
        angle = self.cfg['angle_' + line]
        if line != 'mid':
            rx = self.rx - self.inset - height / 2
            ry = self.ry - self.inset - height / 2
            return _arc(rx, ry, angle, count, -1 if line == 'up' else 1)

        radius = self.cfg['middle_radius'] * self.scale
        bottom = min(radius * self.ratio, (self.ry - self.inset) * 0.91)
        if bottom < radius * self.ratio - 1:
            self._warn('中心文字位置已移至外环内侧，可减小中心位置数值')
        # Fit the baseline into the chord at its actual position.
        half = (self.rx - self.inset) * sqrt(1 - (bottom / (self.ry - self.inset)) ** 2)
        spacing = 2 * min(half, radius * tan(radians(angle) / 2)) / count
        return spacing, [
            ((index - (count - 1) / 2) * spacing, bottom - height / 2, 0)
            for index in range(count)
        ]

    def _place(self, glyph, x, y, label):
        left = round(self.cx + x - glyph.width / 2)
        top = round(self.cy + y - glyph.height / 2)
        box = left, top, left + glyph.width, top + glyph.height
        if left < 0 or top < 0 or box[2] > self.mask.width or box[3] > self.mask.height:
            self._warn(label + '接近画布边界，请检查文字是否完整')
        existing = self.mask.crop(box)
        if ImageChops.multiply(existing, glyph).getextrema()[1] > 128:
            self._warn(label + '与其他图形或文字重叠，可调小字号、五角星或调整角度')
        self.mask.paste(ImageChops.lighter(existing, glyph), (left, top))

    def _text(self, line, label):
        words = self.cfg['words_' + line]
        if not words:
            return
        ratio = self.cfg['font_ratio_' + line]
        requested = max(1, round(self.scale * self.cfg['font_size_' + line]))
        size = min(requested, max(1, round(self.ry * 0.55)))
        stroke = min(round(self.scale * self.cfg['stroke_' + line]), size // 6)
        glyphs = []
        for char in words:
            checkpoint()
            font = self._font(char, size)
            bounds = font.getbbox(char, anchor='ls', stroke_width=stroke)
            glyphs.append((char, font, bounds))
        # Share one baseline across different glyphs, e.g. the descenders of p/g/y.
        top = min(box[1] for _, _, box in glyphs)
        height = max(1, max(box[3] for _, _, box in glyphs) - top)
        width = max(1, max(box[2] - box[0] for _, _, box in glyphs))
        check_dimensions(width, height)
        max_height = self.ry * (0.42 if line == 'up' else 0.32)
        factor = min(1, max_height / height)
        spacing, positions = self._positions(line, height * factor, len(words))
        if width * ratio * factor > spacing * 0.93:
            factor = spacing * 0.93 / (width * ratio)
            _, positions = self._positions(line, height * factor, len(words))
        if size != requested or factor < 0.99:
            self._warn(label + '已按可用空间缩小，可缩短文字或调整布局')
        if height * factor * self.size[0] / self.mask.width < 8:
            self._warn(label + '的导出字高不足 8 像素，建议增加输出宽度或减少字数')

        for (char, font, bounds), (x, y, rotation) in zip(glyphs, positions, strict=True):
            checkpoint()
            if char.isspace():
                continue
            glyph_width = max(1, bounds[2] - bounds[0])
            glyph = Image.new('L', (glyph_width, height), 0)
            ImageDraw.Draw(glyph).text((-bounds[0], -top), char, anchor='ls', font=font,
                                       stroke_width=stroke, fill=255)
            target = max(1, round(glyph_width * ratio * factor)), max(1, round(height * factor))
            glyph = glyph.resize(target, Image.Resampling.LANCZOS)
            if char in _BRACKETS:
                rotation += self.cfg.get('bracket_offset_' + line, 0)
            if rotation:
                glyph = glyph.rotate(rotation, expand=True, resample=Image.Resampling.BICUBIC)
            self._place(glyph, x, y, label)

    def _texture(self, mask):
        strength = self.cfg['texture_strength']
        if not self.cfg['texture_path'] or not strength:
            return mask
        with read_image(self.cfg['texture_path']) as (image, animated):
            if animated:
                self._warn(FIRST_FRAME)
            if image.width > mask.width and image.height > mask.height:
                random = Random(self.cfg['texture_seed'])
                x = random.randint(0, image.width - mask.width)
                y = random.randint(0, image.height - mask.height)
                image = image.crop((x, y, x + mask.width, y + mask.height))
            texture = opaque_rgb(image).convert('L').resize(mask.size, Image.Resampling.LANCZOS)
        checkpoint()
        texture = texture.filter(ImageFilter.GaussianBlur(1))
        return Image.blend(mask, ImageChops.multiply(mask, texture), strength / 100)

    def render(self):
        self._draw_outline()
        for line, label in [('up', '上环文字'), ('mid', '中心文字'), ('down', '下环文字')]:
            self._text(line, label)
        checkpoint()
        mask = self.mask.resize(self.size, Image.Resampling.LANCZOS)
        mask = self._texture(mask)
        if not mask.getbbox():
            raise ValueError('纹理遮住了全部图形，请调低纹理强度或更换图片')
        color = self.cfg['fill']
        mask = mask.point(lambda value: round(value * color[3] / 255))
        if self.cfg['background'] == 'white':
            image = Image.new('RGB', self.size, 'white')
            image.paste(color[:3], (0, 0, *self.size), mask)
        else:
            image = Image.new('RGBA', self.size, color)
            image.putalpha(mask)
        return image, self.warnings
