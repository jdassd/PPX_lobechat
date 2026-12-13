"""PDF page selections shared by read-only plans and file generation.

Page numbers are one-based at every public boundary. Ranges are kept lazy for
large, contiguous selections. Nothing in this module creates output files.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Sequence

from PyPDF2 import PdfWriter

from api.core.context import checkpoint
from api.core.file_rename import validate_leaf
from api.core.outputs import generated_name


def output_stem(value, default: str, extension: str = '.pdf', *, marker='') -> str:
    """A file name field must not redirect the output to a different folder."""
    name = str(value or '').strip()
    if not name:
        return Path(generated_name(default, marker, extension)).stem
    if name.lower().endswith(extension):
        name = name[:-len(extension)].rstrip()
    if name in {'', '.', '..'} or re.search(r'[/\\:\x00-\x1f]', name):
        raise ValueError('请输入文件名，目录请在输出目录中选择')
    validate_leaf(f'{name}{extension}')
    return name


def positive_int(value, label: str, default: int = 1) -> int:
    if value is None or value == '':
        return default
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    if isinstance(value, bool) or not re.fullmatch(r'\d+', str(value).strip()):
        raise ValueError(f'{label}必须是正整数')
    number = int(value)
    if number < 1:
        raise ValueError(f'{label}必须大于 0')
    return number


def page_intervals(value, total=None):
    """Validate the complete expression, even before a document is available."""
    ranges = []
    for raw in re.split(r'[,，;；\r\n]+', str(value or '')):
        part = raw.strip()
        if not part:
            continue
        match = re.fullmatch(r'(\d+)(?:\s*[-–—]\s*(\d+))?', part)
        if not match:
            raise ValueError(f'页码格式有误：{part[:40]}，请使用 1-3,5 这样的格式')
        if max(len(match[1]), len(match[2] or '')) > 18:
            raise ValueError('页码数值过大，请检查选择范围')
        first, last = int(match[1]), int(match[2] or match[1])
        if total is not None and not (1 <= first <= total and 1 <= last <= total):
            raise ValueError(f'页码 {part[:40]} 超出范围，文档共 {total} 页')
        if min(first, last) < 1:
            raise ValueError('页码从 1 开始')
        # Keep the legacy ascending interpretation of an interval like 5-3.
        ranges.append((min(first, last), max(first, last)))
    if not ranges:
        raise ValueError('请设置有效的页码')
    return ranges


def parse_page_spec(value, total: int) -> list[int]:
    """Preserve selection order and skip already selected runs of pages."""
    selected = {}
    for first, last in page_intervals(value, total):
        if len(selected) == total:
            break
        current = first
        while current <= last:
            if current not in selected:
                selected[current] = current + 1
            current = selected[current]
        selected[first] = current
    return list(selected)


def select_pages(total: int, options: dict, *, reader=None) -> Sequence[int]:
    if total < 1:
        raise ValueError('PDF 内无页面')
    mode = options.get('pageMode') or 'legacy'
    if mode == 'legacy':
        mode = 'custom' if str(options.get('pageSpec') or '').strip() else 'range'
    if mode == 'all':
        return range(1, total + 1)
    if mode == 'custom':
        return parse_page_spec(options.get('pageSpec'), total)
    if mode == 'range':
        start = positive_int(options.get('startPage'), '开始页')
        end = positive_int(options.get('endPage'), '结束页', start)
        if start > end:
            raise ValueError('开始页不能大于结束页')
        if end > total:
            raise ValueError(f'结束页超出范围，文档共 {total} 页')
        return range(start, end + 1)
    if mode in {'odd', 'even'}:
        pages = range(1 if mode == 'odd' else 2, total + 1, 2)
    elif mode in {'portrait', 'landscape'} and reader is not None:
        pages = []
        for number in range(1, total + 1):
            checkpoint()
            page = reader.pages[number - 1]
            width, height = page.cropbox.width, page.cropbox.height
            if page.rotation % 180:
                width, height = height, width
            if (width > height) == (mode == 'landscape'):
                pages.append(number)
    else:
        raise ValueError('不支持的选页方式')
    if not pages:
        raise ValueError('没有符合条件的页面，请更换选页方式')
    return pages


def _bookmark_starts(reader, total: int) -> dict[int, str]:
    starts = {}
    for item in reader.outline:
        if isinstance(item, list):
            continue  # nested bookmarks
        checkpoint()
        index = reader.get_destination_page_number(item)
        if index is not None and 0 <= index < total:
            starts.setdefault(index + 1, str(item.title or '').strip()[:100])
    if not starts:
        raise ValueError('未找到指向本文档页面的一级书签，请改用按页数或分割点拆分')
    if 1 not in starts:
        starts[1] = '书签前的页面'
    return starts


def append_pages(writer, reader, pages):
    for number in pages:
        checkpoint()
        writer.add_page(reader.pages[number - 1])


def size_limit(options):
    value = options.get('maxMegabytes')
    mb = float(value) if value is not None and value != '' else 10
    if not math.isfinite(mb) or mb < 0.1:
        raise ValueError('每份文件的大小上限不能小于 0.1 MB')
    return int(mb * 1_000_000)


class _ByteCounter:
    """PdfWriter needs only tell/write. Do not keep a second PDF in memory."""
    def __init__(self):
        self.count = 0

    def write(self, data):
        self.count += len(data)
        return len(data)

    def tell(self):
        return self.count


def _part_size(reader, start, count):
    writer = PdfWriter()
    append_pages(writer, reader, range(start, start + count))
    counter = _ByteCounter()
    writer.write_stream(counter)
    return counter.count


def _size_sections(reader, total, limit):
    """Grow each candidate exponentially, then bisect the last interval."""
    start = 1
    while start <= total:
        remaining = total - start + 1
        low, high = 0, remaining + 1
        count = 1
        size = 0
        while low + 1 < high:
            measured = _part_size(reader, start, count)
            if measured <= limit:
                low, size = count, measured
            else:
                high = count
                if count == 1:
                    raise ValueError(f'第 {start} 页单独导出已达 {measured:,} 字节，超过上限，请调高上限或先压缩')
            if high == remaining + 1:
                count = min(low * 2, remaining)
            else:
                count = (low + high) // 2
        yield range(start, start + low), f'{size:,} 字节'
        start += low


def _split_sections(reader, options, total):
    mode = options.get('splitMode') or 'pages'
    if mode == 'size':
        yield from _size_sections(reader, total, size_limit(options))
        return
    if mode == 'pages':
        size = positive_int(options.get('pagesPerFile'), '每份页数')
        for start in range(1, total + 1, size):
            yield range(start, min(start + size, total + 1)), ''
        return
    if mode == 'bookmarks':
        starts = _bookmark_starts(reader, total)
    elif mode == 'points':
        raw = str(options.get('splitPoints') or '')
        tokens = [part for part in re.split(r'[,，;；\s]+', raw) if part]
        if not tokens:
            raise ValueError('请填写在哪些页之后拆分，例如 3,9')
        starts = {1: ''}
        for part in tokens:
            number = positive_int(part, '分割点')
            if number >= total:
                raise ValueError(f'分割点必须小于总页数 {total}，请填写需要拆分的末页')
            starts[number + 1] = ''
    else:
        raise ValueError('不支持的拆分方式')
    boundaries = sorted(starts) + [total + 1]
    for start, next_start in zip(boundaries, boundaries[1:], strict=False):
        yield range(start, next_start), starts[start]


def _cut_sections(method, reader, options, total):
    mode = options.get('mode') or ('custom' if method == 'pdf_multi_cut' else 'range')
    if method == 'pdf_multi_cut' and mode == 'custom' and not options.get('separatePages'):
        for section in re.split(r'[;；\r\n]+', str(options.get('pageSpec') or '')):
            if section.strip():
                yield parse_page_spec(section, total), ''
        return
    pages = select_pages(total, {**options, 'pageMode': mode}, reader=reader)
    if method == 'pdf_multi_cut':
        for number in pages:
            yield [number], ''
    else:
        yield pages, ''


@dataclass(frozen=True)
class PagePart:
    pages: Sequence[int]
    filename: str
    title: str

    def preview(self) -> dict:
        if isinstance(self.pages, range) and self.pages.step == 1 and len(self.pages) > 1:
            selection = f'{self.pages[0]}–{self.pages[-1]}'
        else:
            selection = ', '.join(map(str, self.pages[:10]))
            if len(self.pages) > 10:
                selection += ' …'
        return {
            'name': self.filename,
            'detail': f'第 {selection} 页' + (f' · {self.title}' if self.title else ''),
            'count': len(self.pages),
        }


def plan_parts(method, reader, options, stem: str) -> list[PagePart]:
    """Validate every section before publishing the first output."""
    total = len(reader.pages)
    if total < 1:
        raise ValueError('PDF 内无页面')
    sections = (_split_sections(reader, options, total) if method == 'pdf_split'
                else _cut_sections(method, reader, options, total))
    width = 2 if method == 'pdf_multi_cut' else 3
    parts = []
    for index, (pages, title) in enumerate(sections, 1):
        checkpoint()
        suffix = '' if method == 'pdf_cut' else f'_part{index:0{width}d}'
        filename = generated_name(stem, suffix, '.pdf') if suffix else f'{stem}.pdf'
        parts.append(PagePart(pages, filename, title))
    if not parts:
        raise ValueError('未提供有效的页码区间')
    return parts
