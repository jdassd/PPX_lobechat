"""Plan redactions in PDF coordinates and preview them in display coordinates."""
from __future__ import annotations

import hashlib
import math
import os
from typing import NamedTuple

import fitz

from api.core.context import checkpoint, iter_progress
from api.core.pdf_access import open_pdf
from api.core.pdf_render import SourceChangedError, page_thumbnail


def check_redaction_source(source, expected):
    """Bind interactive marks to this file, including its canonical path."""
    try:
        path = source.resolve(strict=True)
        stat = path.stat()
    except OSError as exc:
        if not expected:
            raise
        raise SourceChangedError('源 PDF 已无法读取，请重新选择文件并核对遮盖区域') from exc
    legacy = f'{stat.st_size}:{stat.st_mtime_ns}'
    identity = f'{stat.st_dev}:{stat.st_ino}:{stat.st_ctime_ns}:{legacy}'
    digest = hashlib.sha256(os.fsencode(os.path.normcase(path)) + b'\0' + identity.encode('ascii'))
    current = 'redact:' + digest.hexdigest()
    # Historical text-only plans used the ordinary size / mtime signature.
    # Relative rectangles additionally require the exact bound token below.
    if expected and expected not in (current, legacy):
        raise SourceChangedError('源 PDF 已改变，请重新载入并核对遮盖区域')
    return current


def _number(value, total):
    try:
        number = int(value)
    except (TypeError, ValueError, OverflowError):
        number = 0
    if (isinstance(value, bool) or not 1 <= number <= total
            or (isinstance(value, float) and value != number)):
        raise ValueError(f'请选择 1 至 {total} 范围内的整数页码')
    return number


def _paper(page):
    rect = page.rect
    if rect.is_empty or rect.is_infinite or not all(map(math.isfinite, rect)):
        raise ValueError(f'第 {page.number + 1} 页尺寸异常，无法核对遮盖区域')
    # A nonstandard UserUnit or inconsistent crop box can make the rotation
    # matrix disagree with the displayed page. Never silently shift a mark.
    raw = rect * page.derotation_matrix
    if not all(map(math.isfinite, raw)) or abs(raw.x0) > 0.01 or abs(raw.y0) > 0.01:
        raise ValueError(f'第 {page.number + 1} 页旋转后坐标异常，请先规范页面方向与尺寸')
    return rect


def _terms(options):
    text = str(options.get('redactText') or '').strip()
    if not text:
        return ()
    if '\0' in text:
        raise ValueError('查找文字包含空字符，请重新输入')
    # A line break in an older workflow is part of one search phrase.
    if options.get('redactLines') is not True:
        return (text,)
    terms = tuple(dict.fromkeys(line.strip() for line in text.replace('\r', '\n').split('\n') if line.strip()))
    if len(terms) > 100:
        raise ValueError('每次最多检查 100 个不同的查找词，请精简后再试')
    return terms


def _hits(page, terms, stats=None, *, include_outside=False):
    if not terms:
        return []
    # Match Page.search_for defaults in PyMuPDF 1.24.9. TEXTFLAGS_SEARCH is
    # different in this version. Parse the page just once per pass.
    flags = (fitz.TEXT_DEHYPHENATE | fitz.TEXT_PRESERVE_WHITESPACE |
             fitz.TEXT_PRESERVE_LIGATURES | fitz.TEXT_MEDIABOX_CLIP)
    # The default text page is clipped to the visible CropBox. During
    # verification also search the underlying page for recoverable text.
    clip = fitz.INFINITE_RECT() if include_outside else None
    textpage = page.get_textpage(flags=flags, clip=clip)
    regions = {}
    for index, term in enumerate(terms):
        checkpoint()
        found = page.search_for(term, textpage=textpage)
        if not found:
            continue
        if stats is not None:
            info = stats[index]
            info['regionCount'] += len(found)
            info['pageCount'] += 1
            info.setdefault('firstPage', page.number + 1)
        for rect in found:
            if rect.is_empty or rect.is_infinite or not all(map(math.isfinite, rect)):
                raise ValueError(f'第 {page.number + 1} 页文字位置异常，请清空查找文字并手动框选')
            regions[tuple(rect)] = rect
    return list(regions.values())


def redaction_preview(doc, options, signature):
    """Load and search just the requested page, even for an empty result."""
    number = _number(options['previewPage'], doc.page_count)
    page = doc.load_page(number - 1)
    paper = _paper(page)
    rotation = page.rotation_matrix
    matches = []
    for hit in _hits(page, _terms(options)):
        visible = (hit * rotation) & paper
        if not visible.is_empty:
            matches.append([
                (visible.x0 - paper.x0) / paper.width, (visible.y0 - paper.y0) / paper.height,
                (visible.x1 - paper.x0) / paper.width, (visible.y1 - paper.y0) / paper.height,
            ])
    return {
        'code': 0, 'page': number, 'pageCount': doc.page_count, 'sourceSignature': signature,
        'preview': page_thumbnail(page, 1200)['preview'], 'matches': matches,
    }


def _manual_rect(page, entry):
    number = page.number + 1
    relative = 'relativeRect' in entry
    coords = entry.get('relativeRect' if relative else 'rect')
    if (relative and 'rect' in entry) or not isinstance(coords, (list, tuple)) or len(coords) != 4:
        raise ValueError(f'第 {number} 页遮盖区域需要一组左、上、右、下坐标')
    try:
        if any(isinstance(value, bool) for value in coords):
            raise ValueError
        values = tuple(map(float, coords))
    except (TypeError, ValueError, OverflowError):
        raise ValueError(f'第 {number} 页遮盖区域坐标必须为数字') from None
    left, top, right, bottom = values
    if not all(map(math.isfinite, values)) or left >= right or top >= bottom:
        raise ValueError(f'第 {number} 页遮盖区域无效，请重新框选')
    paper = _paper(page)
    if relative:
        if left < 0 or top < 0 or right > 1 or bottom > 1:
            raise ValueError(f'第 {number} 页框选区域超出页面范围')
        rect = fitz.Rect(
            paper.x0 + left * paper.width, paper.y0 + top * paper.height,
            paper.x0 + right * paper.width, paper.y0 + bottom * paper.height,
        ) * page.derotation_matrix
    else:
        # Existing workflows use points relative to the unrotated page.
        rect = fitz.Rect(values)
    if rect.is_empty or rect.is_infinite or not (paper * page.derotation_matrix).contains(rect):
        raise ValueError(f'第 {number} 页遮盖区域超出页面范围或过小，请重新核对')
    return rect


class PageMarks(NamedTuple):
    hits: list
    manual: list

    @property
    def count(self):
        return len(self.hits) + len(self.manual)


def _check_annotations(page, marks):
    number = page.number + 1
    if any(info[1] == fitz.PDF_ANNOT_REDACT for info in page.annot_xrefs()):
        # apply_redactions also commits all previous marks on this page.
        raise ValueError(f'第 {number} 页存在尚未应用的遮盖标记，请先处理原有标记')
    if not marks.manual:
        return
    for annot in page.annots():
        area = annot.rect
        if any(area.intersects(rect) for rect in marks.manual):
            raise ValueError(f'第 {number} 页框选区域与批注重叠，请先处理批注再框选')
    for widget in page.widgets():
        if any(widget.rect.intersects(rect) for rect in marks.manual):
            raise ValueError(f'第 {number} 页框选区域与表单控件重叠，请先处理表单内容再框选')


class RedactionPlan(NamedTuple):
    pages: dict
    terms: tuple
    stats: list

    def verify_saved(self, path, page_count, user_password, owner_password, *,
                     watermark=False, remove_metadata=False):
        """Check the bytes that will be published, not a cached source text page."""
        checkpoint()
        with open_pdf(path) as saved:
            if not saved.is_pdf or bool(saved.needs_pass) != bool(user_password):
                raise ValueError('副本格式或打开密码状态与设置不符，未生成副本')
            if user_password:
                access = saved.authenticate(user_password)
                if access not in (2, 6):
                    raise ValueError('无法使用新打开密码读取副本，未生成副本')
                if owner_password and access != 2:
                    raise ValueError('新打开密码同时具有所有者权限，请更换密码，未生成副本')
            if owner_password and saved.authenticate(owner_password) != 4:
                raise ValueError('无法使用新所有者密码管理副本，未生成副本')
            if saved.page_count != page_count:
                raise ValueError('副本页数与源文档不一致，未生成副本')
            if remove_metadata and any(
                saved.xref_get_key(-1, key)[0] != 'null' for key in ('Info', 'Root/Metadata')
            ):
                raise ValueError('副本中仍有文档属性或文档级 XMP 元数据，未生成副本')
            numbers = range(1, page_count + 1) if self.terms else self.pages
            if not numbers:
                return
            for number in iter_progress(numbers, '正在核对安全副本'):
                page = saved.load_page(number - 1)
                if _hits(page, self.terms):
                    raise ValueError(f'第 {number} 页仍可检索到匹配文字，未生成副本')
                if _hits(page, self.terms, include_outside=True):
                    raise ValueError(f'第 {number} 页扩大检索范围后仍有匹配文字，请核对裁切范围外的内容，未生成副本')
                marks = self.pages.get(number)
                if marks and not watermark:
                    _check_manual_text(page, marks.manual)


def redaction_plan(doc, options, signature):
    """Preview and export use the same plan. Never echo the search query."""
    terms = _terms(options)
    stats = [{'index': i + 1, 'regionCount': 0, 'pageCount': 0} for i in range(len(terms))]
    entries = options.get('redactions')
    if entries is None:
        entries = []
    if not isinstance(entries, list):
        raise ValueError('遮盖区域格式不正确')
    manual = {}
    for entry in entries:
        checkpoint()
        if not isinstance(entry, dict):
            raise ValueError('遮盖区域格式不正确')
        if 'relativeRect' in entry and options.get('sourceSignature') != signature:
            raise ValueError('手动框选需要当前 PDF 的预览记录，请重新载入后框选')
        number = _number(entry.get('page'), doc.page_count)
        manual.setdefault(number, []).append(entry)

    areas = {}
    numbers = range(1, doc.page_count + 1) if terms else sorted(manual)
    for number in iter_progress(numbers, '正在核对遮盖范围'):
        page = doc.load_page(number - 1)
        marks = PageMarks(_hits(page, terms, stats), [_manual_rect(page, entry) for entry in manual.get(number, ())])
        if marks.count:
            _check_annotations(page, marks)
            areas[number] = marks
    missing = [str(info['index']) for info in stats if not info['regionCount']]
    if missing:
        if len(terms) == 1:
            raise ValueError('文档文字层未找到匹配内容，未生成副本。请核对文字，或清空查找文字后手动框选')
        labels = '、'.join(missing[:12]) + (' 等' if len(missing) > 12 else '')
        raise ValueError(f'第 {labels} 项共 {len(missing)} 个查找词未命中，未生成副本。请按去重后的顺序核对，或移除未命中词并手动框选')
    return RedactionPlan(areas, terms, stats)


def apply_redactions(page, marks):
    # PyMuPDF would otherwise remove and restore page rotation separately
    # around each annotation. Keep a single unrotated space for the full edit.
    rotation = page.rotation
    if rotation:
        page.set_rotation(0)
    try:
        _apply_unrotated(page, marks)
    finally:
        if rotation:
            page.set_rotation(rotation)


def _apply_unrotated(page, marks):
    for group in (marks.hits, marks.manual):
        for rect in group:
            checkpoint()
            page.add_redact_annot(rect, fill=(0, 0, 0))
    # PyMuPDF 1.24.9 removes overlapping image pixels and text. For manual
    # marks also remove vector paths crossing the box, including outlines.
    if not page.apply_redactions(images=2, graphics=2 if marks.manual else 1, text=0):
        raise ValueError(f'第 {page.number + 1} 页未能应用遮盖，未生成副本')
    # Verify before a watermark is added. It may legitimately cross a box.
    _check_manual_text(page, marks.manual)


def _check_manual_text(page, rectangles):
    if not rectangles:
        return
    textpage = page.get_textpage()
    for rect in rectangles:
        checkpoint()
        if page.get_textbox(rect, textpage=textpage).strip():
            raise ValueError(f'第 {page.number + 1} 页框选区域仍有可提取文字，未生成副本')
