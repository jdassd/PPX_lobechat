#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Local PNG preview and export for simple circular and elliptical graphics."""
from __future__ import annotations

import base64
import re
from datetime import datetime
from io import BytesIO
from pathlib import Path

from api.core.context import TaskCancelled, checkpoint
from api.core.image_render import number, output_name, rgb_color
from api.core.outputs import write_output
from api.core.seal_renderer import SealRenderer, is_cjk
from pyapp.config.config import Config

_FONT_CANDIDATES_ZH = [
    'C:/Windows/Fonts/simsun.ttc',
    'C:/Windows/Fonts/msyh.ttc',
    'C:/Windows/Fonts/simhei.ttf',
    '/System/Library/Fonts/PingFang.ttc',
    '/System/Library/Fonts/STHeiti Medium.ttc',
    '/System/Library/Fonts/Songti.ttc',
    '/Library/Fonts/Arial Unicode.ttf',
    '/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc',
    '/usr/share/fonts/truetype/wqy/wqy-microhei.ttc',
    '/usr/share/fonts/truetype/arphic/ukai.ttc',
    '/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc'
]

_FONT_CANDIDATES_LATIN = [
    'C:/Windows/Fonts/arial.ttf',
    'C:/Windows/Fonts/segoeui.ttf',
    '/System/Library/Fonts/SFNS.ttf',
    '/System/Library/Fonts/Helvetica.ttc',
    '/Library/Fonts/Arial.ttf',
    '/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf',
    '/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf'
]


def _file(value, label):
    if isinstance(value, dict):
        value = value.get('path')
    if not value:
        return ''
    path = Path(value).expanduser()
    if not path.is_file():
        raise FileNotFoundError(f'{label}文件不存在：{value}')
    return str(path)


def _font_path(options, chinese):
    label = '中文字体' if chinese else '英文字体'
    key, old = ('fontChinesePath', 'font_chinese_path') if chinese else ('fontLatinPath', 'font_latin_path')
    user_path = _file(options.get(key) or options.get(old), label)
    if user_path:
        return user_path
    candidates = _FONT_CANDIDATES_ZH if chinese else _FONT_CANDIDATES_LATIN + _FONT_CANDIDATES_ZH
    for path in candidates:
        if Path(path).is_file():
            return path
    raise FileNotFoundError(f'未找到可用的{label}，请选择本地字体文件')


def _fill(opts):
    color = opts.get('color') or '#d4252c'
    alpha = number(opts, 'alpha', 220, 30, 255)
    # Older colour pickers stored CSS rgba() even though opacity is a separate control.
    if isinstance(color, str):
        value = color.strip()
        if re.fullmatch(r'([a-f\d]{3}|[a-f\d]{6})', value, re.I):
            value = '#' + value
        rgba = re.fullmatch(r'rgba\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)\s*,\s*[\d.]+\s*\)', value, re.I)
        color = rgba.groups() if rgba else rgb_color(value)
    if not isinstance(color, (list, tuple)) or len(color) < 3:
        raise ValueError('印章颜色格式无效')
    rgb = [number({'color': item}, 'color', 0, 0, 255) for item in color[:3]]
    return (*rgb, alpha)


def _config(opts):
    template = str(opts.get('template') or 'round')
    if template not in {'round', 'ellipse'}:
        raise ValueError('请选择圆形或椭圆形模板')
    background = opts.get('background') or 'transparent'
    if background not in {'transparent', 'white'}:
        raise ValueError('请选择透明或白色背景')
    config = {
        'template': template,
        'ellipse_ratio': number(opts, 'ellipseRatio', 0.72, 0.45, 0.95, integer=False),
        'outer_radius': number(opts, 'outerRadius', 240, 120, 400),
        'edge': number(opts, 'edge', 8, 2, 40),
        'border': number(opts, 'border', 14, 6, 40),
        'star_radius': number(opts, 'starRadius', 86, 30, 200),
        'star_enabled': bool(opts.get('starEnabled', True)),
        'middle_radius': number(opts, 'middleRadius', 150, 60, 260),
        'fill': _fill(opts),
        'output_width': number(opts, 'outputWidth', None, 64, 4096),
        'dpi': number(opts, 'outputDpi', 300, 36, 2400),
        'background': background,
        'texture_strength': number(opts, 'textureStrength', 100, 0, 100),
        'texture_seed': number(opts, 'textureSeed', 0, -2**53 + 1, 2**53 - 1),
    }
    config['texture_path'] = _file(opts.get('texturePath'), '纹理') if config['texture_strength'] else ''
    lines = [
        ('up', 'Top', '本地图形示例', (86, 24, 160), 0.66, 2, 270),
        ('mid', 'Middle', '示例', (60, 20, 120), 0.72, 1, 72),
        ('down', 'Bottom', 'DESIGN', (32, 12, 80), 1.0, 1, 60),
    ]
    text = ''
    for line, field, fallback, sizes, ratio, stroke, angle in lines:
        key = field.lower()
        words = str(opts.get(key + 'Text', fallback) or '').strip()
        if len(words) > 128 or any(char in words for char in '\n\r\t'):
            raise ValueError('每段文字最多填写 128 个字符，请使用单行文字')
        text += words
        config['words_' + line] = words
        config['font_size_' + line] = number(opts, 'fontSize' + field, *sizes)
        config['font_ratio_' + line] = number(opts, 'fontRatio' + field, ratio, 0.3,
                                              1.5 if line == 'down' else 1.2, integer=False)
        config['stroke_' + line] = number(opts, 'stroke' + field, stroke, 0, 4)
        config['angle_' + line] = number(opts, key + 'Angle', angle, 1,
                                         179 if line == 'mid' else 360, integer=False)
        if line != 'mid':
            config['bracket_offset_' + line] = number(opts, 'bracketOffset' + field, 0, -360, 360,
                                                      integer=False)
    if any(is_cjk(char) for char in text):
        config['font_chinese'] = _font_path(opts, True)
    if any(not is_cjk(char) for char in text):
        config['font_latin'] = _font_path(opts, False)
    return config


def _destination(opts):
    if opts.get('outputPath'):
        target = Path(opts['outputPath']).expanduser()
        return target.with_name(output_name(target.name, 'seal', 'png'))
    folder = Path(opts.get('outputDir') or Path(Config.downloadDir) / 'seals').expanduser()
    fallback = 'seal_' + datetime.now().strftime('%Y%m%d_%H%M%S')
    return folder / output_name(opts.get('outputName'), fallback, 'png')


class Seal:
    """Generate local artwork using the same encoded bytes for preview and export."""

    def seal_generate(self, options=None):
        if options is not None and not isinstance(options, dict):
            return {'code': -1, 'msg': '参数格式错误'}
        try:
            opts = options or {}
            mode = str(opts.get('mode') or 'preview').lower()
            if mode not in {'preview', 'export'}:
                raise ValueError('请选择预览或导出')
            target = _destination(opts) if mode == 'export' else None
            config = _config(opts)
            image, warnings = SealRenderer(config).render()
            dpi = config['dpi']
            with image, BytesIO() as buffer:
                image.save(buffer, format='PNG', dpi=(dpi, dpi))
                data = buffer.getvalue()
                width, height = image.size
            checkpoint()
            output = write_output(target, lambda path: path.write_bytes(data)) if target else None
            return {
                'code': 0, 'msg': '已导出印章图片' if output else '预览已生成',
                'preview': 'data:image/png;base64,' + base64.b64encode(data).decode('ascii'),
                'output': str(output) if output else '', 'outputDir': str(output.parent) if output else '',
                'width': width, 'height': height, 'dpi': dpi, 'bytes': len(data),
                'background': config['background'], 'warnings': warnings,
            }
        except TaskCancelled:
            raise
        except Exception as exc:
            return {'code': -1, 'msg': f'生成失败：{exc}'}

    def seal_generate_preview(self, options=None):
        if options is not None and not isinstance(options, dict):
            return {'code': -1, 'msg': '参数格式错误'}
        return self.seal_generate({**(options or {}), 'mode': 'preview'})
