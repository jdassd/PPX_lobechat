#!/usr/bin/env python3
# -*- coding: utf-8 -*-
'''
Author: Codex
Date: 2026-06-07
Description: Word(.docx) 工具相关 API —— 拆分(多文件)、切割(保留指定页)、合并

“按页码”相关能力说明：
  .docx 没有原生的“页”概念（页由排版引擎实时计算）。本模块通过调用本机
  LibreOffice 将文档转换为 PDF，得到当前环境下的分页，再用 PyMuPDF
  解析每个内容块所落的页码，建立“内容块 → 页码”映射。真正的拆分/切割始终在
  原始文档上以“复制后删除多余元素”的方式完成，尽可能保留原文档格式；跨页内容块在边界不完整时拒绝裁切。
'''

import base64
import copy
import re
import shutil
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Dict, List

import fitz  # PyMuPDF
from docx import Document
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docxcompose.composer import Composer

from api.core.context import TaskCancelled, checkpoint, iter_progress
from api.core.export_resume import export_parts
from api.core.office_pdf import render_office_pdf
from api.core.office_runtime import find_libreoffice
from api.core.outputs import atomic_output, generated_name, write_output
from api.core.pdf_access import open_pdf
from api.core.pdf_render import check_source
from api.core.word_merge import inspect_queue, verify_queue
from api.core.word_replacement import compile_rules, replace_document
from api.core.word_table_ranges import check_table_cut, vertical_joins
from api.format_center import discover_flyingmouse_runtime
from api.utils.validators import ensure_output_directory

_MARKER_RE = re.compile(r'PPXMK(\d+)Z')
_GROUPS = {qn(tag) for tag in ('w:sdt', 'w:customXml', 'w:ins', 'w:del', 'w:moveFrom', 'w:moveTo', 'w:altChunk')}
_OBJECTS = {qn(tag) for tag in ('w:drawing', 'w:object', 'w:pict', 'w:fldChar', 'w:sym')}


class WordTool():
    '''Word(.docx) 相关功能：拆分、切割、合并'''

    def _ensure_word_file(self, file_path: str) -> Path:
        if not file_path:
            raise ValueError('请选择 Word 文件')
        path = Path(file_path)
        if not path.is_file():
            raise FileNotFoundError(f'文件不存在：{path}')
        if path.suffix.lower() == '.doc':
            raise ValueError('暂不支持旧版 .doc 格式，请先另存为 .docx')
        if path.suffix.lower() != '.docx':
            raise ValueError('仅支持 .docx 文件')
        return path

    def _timestamp(self) -> str:
        return datetime.now().strftime('%Y%m%d_%H%M%S')

    def _compose_output_path(self, directory: str, filename: str, source: Path, suffix: str) -> str:
        if directory or filename:
            safe_dir = Path(directory) if directory else source.parent
            safe_dir.mkdir(parents=True, exist_ok=True)
            filename = filename or generated_name(source.stem, f'_{suffix}_{self._timestamp()}', '.docx')
            if Path(filename).name != filename:
                raise ValueError('输出文件名不能包含目录分隔符')
            safe_name = filename if filename.lower().endswith('.docx') else f'{filename}.docx'
            return str(safe_dir / safe_name)
        return ''

    def _resolve_output_path(self, source: Path, output_path: str, suffix: str) -> Path:
        if output_path:
            dest = Path(output_path)
            dest.parent.mkdir(parents=True, exist_ok=True)
        else:
            dest = source.parent / generated_name(source.stem, f'_{suffix}_{self._timestamp()}', '.docx')
        return dest

    def _parse_page_spec(self, spec: str, total: int) -> List[int]:
        '''解析 "1-3,5,8" 形式的页码表达式，返回去重后的有序页码列表。'''
        pages = set()
        for chunk in re.split(r'[,，、;；]', spec.strip()):
            match = re.fullmatch(r'(\d+)(?:\s*[-–—~～至]\s*(\d+))?', chunk.strip())
            if not match:
                raise ValueError(f'无法识别页码“{chunk}”，请按 1-3,5,8 填写')
            start, end = int(match[1]), int(match[2] or match[1])
            if not (1 <= start <= total and 1 <= end <= total):
                raise ValueError(f'页码“{chunk}”超出文档范围（1–{total}）')
            pages.update(range(min(start, end), max(start, end) + 1))
        return sorted(pages)

    # --- 文档结构辅助 -------------------------------------------------

    def _content_blocks(self, document: Document) -> List:
        """Treat content controls and tables with wrapped rows as indivisible blocks."""
        blocks = []
        for child in document.element.body.iterchildren():
            if child.tag == qn('w:p') or child.tag in _GROUPS:
                blocks.append(child)
            elif child.tag == qn('w:tbl'):
                if any(element.tag in _GROUPS for element in child):
                    blocks.append(child)
                else:
                    blocks.extend(child.findall(qn('w:tr')))
        return blocks

    @staticmethod
    def _repeated_header(block):
        if block.tag != qn('w:tr'):
            return False
        header = block.find('./' + qn('w:trPr') + '/' + qn('w:tblHeader'))
        return header is not None and header.get(qn('w:val')) not in {'0', 'false', 'off'}

    def _has_page_break(self, paragraph_el) -> bool:
        '''段落是否包含手动分页符（run 级 <w:br w:type="page"/>）。'''
        for br in paragraph_el.iter(qn('w:br')):
            if br.get(qn('w:type')) == 'page':
                return True
        return False

    def _has_section_break(self, paragraph_el) -> bool:
        '''段落是否为分节符（pPr 内嵌 sectPr，意味着下一段开始新节/新页）。'''
        pPr = paragraph_el.find(qn('w:pPr'))
        if pPr is not None and pPr.find(qn('w:sectPr')) is not None:
            return True
        return False

    def _style_id_of(self, paragraph_el) -> str:
        pPr = paragraph_el.find(qn('w:pPr'))
        if pPr is None:
            return ''
        pStyle = pPr.find(qn('w:pStyle'))
        if pStyle is None:
            return ''
        return pStyle.get(qn('w:val')) or ''

    def _is_heading(self, paragraph_el, id_to_name: Dict[str, str], level: int) -> bool:
        if paragraph_el.tag != qn('w:p'):
            return False
        style_id = self._style_id_of(paragraph_el)
        outline = paragraph_el.find('./' + qn('w:pPr') + '/' + qn('w:outlineLvl'))
        if outline is not None:
            return outline.get(qn('w:val')) == str(level - 1)
        for value in (style_id, id_to_name.get(style_id) or ''):
            if ''.join(value.lower().split()) in {f'heading{level}', f'标题{level}'}:
                return True
        return False

    def _segments_by_count(self, total: int, per_file: int) -> List[range]:
        per_file = max(1, per_file)
        return [range(start, min(start + per_file, total)) for start in range(0, total, per_file)]

    def _segments_by_boundaries(self, total: int, boundaries: List[int]) -> List[range]:
        '''根据切点(每段起始下标)生成连续区间。'''
        points = sorted({b for b in boundaries if 0 <= b < total})
        if not points or points[0] != 0:
            points = [0] + points
        segments: List[range] = []
        for idx, start in enumerate(points):
            end = points[idx + 1] if idx + 1 < len(points) else total
            if start < end:
                segments.append(range(start, end))
        return segments

    @staticmethod
    def _section_properties(blocks, body):
        boundaries = []
        inherited = {}
        for index, block in enumerate(blocks):
            section = block.find('./' + qn('w:pPr') + '/' + qn('w:sectPr')) if block.tag == qn('w:p') else None
            if section is not None:
                boundaries.append((index, section))
        final = body.find(qn('w:sectPr'))
        if final is not None or not boundaries or boundaries[-1][0] < len(blocks) - 1:
            boundaries.append((len(blocks) - 1, final if final is not None else OxmlElement('w:sectPr')))
        mapping, start = {}, 0
        for section_index, (end, properties) in enumerate(boundaries):
            properties = copy.deepcopy(properties)
            for reference in list(properties):
                if reference.tag in {qn('w:headerReference'), qn('w:footerReference')}:
                    inherited[(reference.tag, reference.get(qn('w:type')))] = copy.deepcopy(reference)
            explicit = {(reference.tag, reference.get(qn('w:type'))) for reference in properties}
            for key, reference in inherited.items():
                if key not in explicit:
                    properties.insert(0, copy.deepcopy(reference))
            for index in range(start, end + 1):
                mapping[index] = (section_index, properties)
            start = end + 1
        return mapping

    def _write_segment(self, source: Path, dest: Path, keep_indices, *, consume_breaks=False, source_version=None) -> Path:
        '''复制源文件后裁剪正文，仅保留指定下标的内容块，最大限度保留样式/图片/页眉页脚。'''
        checkpoint()
        with atomic_output(dest) as (temporary, final):
            shutil.copyfile(source, temporary)
            if source_version:
                check_source(source, source_version)
            doc = Document(str(temporary))
            blocks = self._content_blocks(doc)
            keep = set(keep_indices)
            body = doc.element.body
            section_map = self._section_properties(blocks, body)
            row_indices = {block: index for index, block in enumerate(blocks) if block.tag == qn('w:tr')}
            whole_tables = {block for block in blocks if block.tag == qn('w:tbl')}
            for table in body.findall(qn('w:tbl')):
                if table in whole_tables:
                    continue
                rows = table.findall(qn('w:tr'))
                if any(row_indices[row] in keep for row in rows):
                    for row in rows:
                        if self._repeated_header(row):
                            keep.add(row_indices[row])
            for index, block in enumerate(blocks):
                if index not in keep:
                    block.getparent().remove(block)
            for table in list(body.findall(qn('w:tbl'))):
                if table not in whole_tables and not table.findall(qn('w:tr')):
                    body.remove(table)
            retained = [(index, block) for index, block in enumerate(blocks) if index in keep]
            for _, block in retained:
                if block.tag == qn('w:p'):
                    if consume_breaks:
                        before = block.find('./' + qn('w:pPr') + '/' + qn('w:pageBreakBefore'))
                        if before is not None and before.get(qn('w:val')) not in {'0', 'false', 'off'}:
                            before.getparent().remove(before)
                        for br in list(block.iter(qn('w:br'))):
                            if br.get(qn('w:type')) == 'page':
                                br.getparent().remove(br)
                    section = block.find('./' + qn('w:pPr') + '/' + qn('w:sectPr'))
                    if section is not None:
                        section.getparent().remove(section)
            existing = body.find(qn('w:sectPr'))
            if existing is not None:
                body.remove(existing)
            for position, (index, block) in enumerate(retained):
                section_index, properties = section_map[index]
                is_last = position == len(retained) - 1
                if not is_last and section_map[retained[position + 1][0]][0] == section_index:
                    continue
                if is_last:
                    body.append(copy.deepcopy(properties))
                else:
                    if block.tag != qn('w:p'):
                        paragraph = OxmlElement('w:p')
                        previous = block.getparent() if block.tag == qn('w:tr') else block
                        previous.addnext(paragraph)
                    else:
                        paragraph = block
                    p_pr = paragraph.find(qn('w:pPr'))
                    if p_pr is None:
                        p_pr = OxmlElement('w:pPr')
                        paragraph.insert(0, p_pr)
                    p_pr.append(copy.deepcopy(properties))
            doc.save(str(temporary))
            if source_version:
                check_source(source, source_version)
        return final

    # --- 真实分页(LibreOffice + PyMuPDF) ------------------------------

    def _locate_soffice(self) -> str:
        '''定位本机 LibreOffice 可执行文件。'''
        command = find_libreoffice(discover_flyingmouse_runtime())
        if command:
            return command
        raise RuntimeError('未检测到 LibreOffice，按页码功能需要先安装 LibreOffice')

    def _insert_marker(self, block, index: int, at_end=False) -> None:
        '''在内容块起始处插入一个 1pt 的唯一标记 run，仅用于分页定位。'''
        if block.tag == qn('w:tr'):
            for cell in block.findall(qn('w:tc')):
                paragraphs = cell.findall('.//' + qn('w:p'))
                if paragraphs:
                    self._insert_marker(paragraphs[-1] if at_end else paragraphs[0], index, at_end)
            return
        if block.tag == qn('w:p'):
            target_p = block
        elif block.tag == qn('w:tbl') or block.tag in _GROUPS:
            paragraphs = block.findall('.//' + qn('w:p'))
            target_p = (paragraphs[-1] if at_end else paragraphs[0]) if paragraphs else None
            if target_p is None:
                return
        else:
            return
        token = f'PPXMK{index:05d}Z'
        run = OxmlElement('w:r')
        rPr = OxmlElement('w:rPr')
        for tag in ('w:sz', 'w:szCs'):
            el = OxmlElement(tag)
            el.set(qn('w:val'), '2')  # 半磅，2 => 1pt，尽量减少对排版的扰动
            rPr.append(el)
        run.append(rPr)
        text = OxmlElement('w:t')
        text.set(qn('xml:space'), 'preserve')
        text.text = token
        run.append(text)
        if at_end:
            target_p.append(run)
            return
        pPr = target_p.find(qn('w:pPr'))
        if pPr is not None:
            pPr.addnext(run)
        else:
            target_p.insert(0, run)

    def _convert_to_pdf(self, soffice: str, src_docx: Path, out_dir: Path) -> Path:
        return render_office_pdf(soffice, src_docx, out_dir)

    def _page_spans(self, source, *, table_checks=None):
        soffice = self._locate_soffice()
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            marked = tmp / 'marked.docx'
            doc = Document(str(source))
            blocks = self._content_blocks(doc)
            if table_checks is not None:
                table_checks.update(vertical_joins(blocks, self._repeated_header))
            control_only = {index for index, block in enumerate(blocks)
                            if block.tag == qn('w:p') and (self._has_page_break(block) or self._has_section_break(block))
                            and not any(node.text for node in block.iter(qn('w:t')))
                            and not any(node.tag in _OBJECTS for node in block.iter())}
            for index, block in enumerate(blocks):
                self._insert_marker(block, index * 2)
                self._insert_marker(block, index * 2 + 1, at_end=True)
            doc.save(str(marked))
            pdf = self._convert_to_pdf(soffice, marked, tmp)
            original_pdf = self._convert_to_pdf(soffice, source, tmp / 'original')
            token_page = {}
            with open_pdf(str(pdf)) as pdoc, open_pdf(str(original_pdf)) as original:
                total_pages = pdoc.page_count
                if total_pages != original.page_count:
                    raise ValueError('定位标记影响分页，请改用结构拆分或 PDF 页面工具')
                for pno in range(total_pages):
                    checkpoint()
                    text = pdoc[pno].get_text('text')
                    original_text = original[pno].get_text('text')
                    normalized = re.sub(r'\s+', '', _MARKER_RE.sub('', text))
                    if _MARKER_RE.search(original_text) or normalized != re.sub(r'\s+', '', original_text):
                        raise ValueError(f'第 {pno + 1} 页无法可靠定位，请改用结构拆分或 PDF 页面工具')
                    for match in _MARKER_RE.finditer(text):
                        token = int(match.group(1))
                        block = blocks[token // 2]
                        repeated_header = self._repeated_header(block)
                        if token % 2 and not repeated_header:
                            token_page[token] = max(token_page.get(token, 1), pno + 1)
                        else:
                            token_page.setdefault(token, pno + 1)
            spans = []
            for index in range(len(blocks)):
                if index in control_only:
                    spans.append((0, 0))
                    continue
                if index * 2 not in token_page or index * 2 + 1 not in token_page:
                    raise ValueError(f'无法定位第 {index + 1} 个内容块，请使用结构拆分')
                spans.append((token_page[index * 2], token_page[index * 2 + 1]))
            return spans, max(total_pages, 1)

    def _indices_for_pages(self, spans, selected):
        keep = []
        for index, (start, end) in enumerate(spans):
            occupied = set(range(start, end + 1))
            if occupied.intersection(selected):
                if not occupied.issubset(selected):
                    raise ValueError(f'第 {index + 1} 个内容块跨越 {start}–{end} 页，请包含完整内容块，或用 PDF 页面工具精确裁切')
                keep.append(index)
        return keep

    def word_preview(self, options=None):
        try:
            opts = options or {}
            source = self._ensure_word_file(opts.get('filePath', ''))
            version = check_source(source, opts.get('sourceSignature'))
            doc = Document(str(source))
            blocks = self._content_blocks(doc)
            offset, limit = max(0, int(opts.get('offset') or 0)), min(50, max(1, int(opts.get('limit') or 20)))
            outline = [{'index': index, 'kind': 'tableRow' if block.tag == qn('w:tr') else 'paragraph' if block.tag == qn('w:p') else 'group',
                        'text': ''.join(node.text or '' for node in block.iter(qn('w:t')))[:500], 'style': self._style_id_of(block),
                        'sectionBreak': self._has_section_break(block)}
                       for index, block in enumerate(blocks[offset:offset + limit], offset)]
            result = {'code': 0, 'msg': '结构预览完成', 'blocks': outline, 'blockCount': len(blocks),
                      'sectionCount': len(doc.sections), 'pages': []}
            if opts.get('renderPages'):
                with tempfile.TemporaryDirectory() as temp:
                    pdf = self._convert_to_pdf(self._locate_soffice(), source, Path(temp))
                    with open_pdf(pdf) as document:
                        result['pageCount'] = document.page_count
                        page_start = max(0, int(opts.get('pageOffset') or 0))
                        for index in range(page_start, min(page_start + 6, document.page_count)):
                            page = document[index]
                            scale = min(0.8, 1400 / max(1, page.rect.width, page.rect.height))
                            pixmap = page.get_pixmap(matrix=fitz.Matrix(scale, scale), alpha=False)
                            result['pages'].append({'page': index + 1, 'preview': 'data:image/png;base64,' + base64.b64encode(pixmap.tobytes('png')).decode()})
            result['sourceSignature'] = check_source(source, version)
            return result
        except Exception as exc:
            return {'code': -1, 'msg': f'预览失败：{exc}'}

    # --- 对外 API ----------------------------------------------------

    def word_page_count(self, options: Dict = None):
        '''返回文档的真实页数（供前端按页码功能展示/校验）。'''
        try:
            opts = options if isinstance(options, dict) else {}
            source = self._ensure_word_file(opts.get('filePath', ''))
            version = check_source(source, opts.get('sourceSignature'))
            with tempfile.TemporaryDirectory() as temp:
                pdf = self._convert_to_pdf(self._locate_soffice(), source, Path(temp))
                with open_pdf(pdf) as document:
                    total_pages = document.page_count
            return {'code': 0, 'msg': f'共 {total_pages} 页', 'pages': total_pages,
                    'sourceSignature': check_source(source, version)}
        except Exception as exc:
            return {'code': -1, 'msg': f'页数计算失败：{exc}'}

    def _manual_segments(self, blocks):
        """Split at paragraph edges. A break in the middle of content cannot be removed safely."""
        segments, current = [], []
        for index, block in enumerate(blocks):
            if block.tag != qn('w:p'):
                current.append(index)
                continue
            events = []
            for element in block.iter():
                if element.tag == qn('w:br') and element.get(qn('w:type')) == 'page':
                    events.append('break')
                elif (element.tag == qn('w:t') and (element.text or '').strip()) or element.tag in _OBJECTS:
                    events.append('content')
            before = block.find('./' + qn('w:pPr') + '/' + qn('w:pageBreakBefore'))
            starts_page = before is not None and before.get(qn('w:val')) not in {'0', 'false', 'off'}
            ends_section = self._has_section_break(block)
            if 'break' in events and 'content' in events:
                first = events.index('content')
                last = len(events) - 1 - events[::-1].index('content')
                if 'break' in events[first:last]:
                    raise ValueError(f'第 {index + 1} 个内容块的分页符前后都有文字或对象，请先将分页符放在段落之间')
            if current and (starts_page or events[:1] == ['break']):
                segments.append(current)
                current = []
            if 'content' in events or not ('break' in events or ends_section):
                current.append(index)
            if current and (ends_section or events[-1:] == ['break']):
                segments.append(current)
                current = []
        if current:
            segments.append(current)
        if len(segments) < 2:
            raise ValueError('未检测到可以拆分的分页符或分节符')
        return segments

    def _split_plan(self, source, opts):
        mode = str(opts.get('mode') or 'pages').lower()
        document = Document(str(source))
        blocks = self._content_blocks(document)
        total = len(blocks)
        if not total:
            raise ValueError('文档没有可拆分的内容')
        total_pages, page_ranges, boundaries, spans = None, [], [], None
        if mode == 'pages':
            per_file = max(1, int(opts.get('pagesPerFile') or 1))
            spans, total_pages = self._page_spans(source)
            batches = {}
            for index, (start, end) in enumerate(spans):
                if start == 0 and end == 0:
                    continue
                batch = (start - 1) // per_file
                if batch != (end - 1) // per_file:
                    raise ValueError(f'第 {index + 1} 个内容块跨越 {start}–{end} 页，请调整每份页数或使用 PDF 页面工具')
                batches.setdefault(batch, []).append(index)
            segments = [batches[batch] for batch in sorted(batches)]
            page_ranges = [f'{batch * per_file + 1}–{min((batch + 1) * per_file, total_pages)}' for batch in sorted(batches)]
            if not segments:
                raise ValueError('未能按页码拆分')
        elif mode == 'paragraphs':
            segments = self._segments_by_count(total, int(opts.get('paragraphsPerFile') or 10))
        elif mode == 'pagebreak':
            segments = self._manual_segments(blocks)
        elif mode == 'heading':
            level = int(opts.get('headingLevel') or 1)
            if not 1 <= level <= 9:
                raise ValueError('标题级别应在 1–9 之间')
            styles = {style.style_id: style.name for style in document.styles}
            boundaries = [index for index, block in enumerate(blocks) if self._is_heading(block, styles, level)]
            segments = self._segments_by_boundaries(total, boundaries)
            if len(segments) < 2:
                raise ValueError(f'未检测到可拆分的 {level} 级标题，请检查标题样式或大纲级别')
        else:
            raise ValueError('未知的拆分模式')
        if len(segments) > 500:
            raise ValueError('拆分份数超过 500，请调整参数')

        base = str(opts.get('outputName') or source.stem).strip()
        if base.lower().endswith('.docx'):
            base = base[:-5]
        if not base or base in {'.', '..'} or any(symbol in base for symbol in '/\\:'):
            raise ValueError('请输入有效的文件名前缀，不能包含路径')
        parts = []
        joins = vertical_joins(blocks, self._repeated_header)
        for part, indices in enumerate(segments, 1):
            warning = check_table_cut(joins, indices, spans, part)
            first = blocks[indices[0]]
            title = ''.join(node.text or '' for node in first.iter(qn('w:t'))).strip()
            marker = f'_part{part:03}'
            name = f'{base}{marker}.docx' if opts.get('outputName') else generated_name(base, marker, '.docx')
            if mode == 'heading' and opts.get('useHeadingName'):
                chapter = title if indices[0] in boundaries else '前言'
                safe = re.sub(r'[<>:"/\\|?*\x00-\x1f]', '_', chapter)[:55].strip(' .')
                name = f'{part:03}_{safe or "未命名章节"}.docx'
            parts.append({
                'name': name, 'firstText': title[:120], 'blockCount': len(indices),
                'tableWarning': warning,
                'range': f'第 {page_ranges[part - 1]} 页' if page_ranges else f'内容块 {indices[0] + 1}–{indices[-1] + 1}',
            })
        return segments, parts, total_pages

    @staticmethod
    def _split_warning(parts):
        notices = [part['tableWarning'] for part in parts if part.get('tableWarning')]
        if len(notices) <= 2:
            return ' '.join(notices)
        return f'{notices[0]} 共 {len(notices)} 份涉及可能的纵向合并，请在拆分预览中查看。'

    def word_split_preview(self, options=None):
        try:
            opts = options if isinstance(options, dict) else {}
            source = self._ensure_word_file(opts.get('filePath', ''))
            version = check_source(source, opts.get('sourceSignature'))
            _, parts, pages = self._split_plan(source, opts)
            return {'code': 0, 'dryRun': True, 'parts': parts, 'totalPages': pages,
                    'tableWarning': self._split_warning(parts),
                    'sourceSignature': check_source(source, version),
                    'msg': f'预计生成 {len(parts)} 个文件，实际文件名会避让同名文件'}
        except TaskCancelled:
            raise
        except Exception as exc:
            return {'code': -1, 'msg': f'预览拆分失败：{exc}'}

    def word_split(self, options: Dict = None):
        """Export the same page or structural segments shown in the preview."""
        try:
            opts = options if isinstance(options, dict) else {}
            source = self._ensure_word_file(opts.get('filePath', ''))
            version = check_source(source, opts.get('sourceSignature'))
            segments, parts, total_pages = self._split_plan(source, opts)
            check_source(source, version)
            out_dir = ensure_output_directory(source, opts.get('outputDir', ''), 'split')
            consume = str(opts.get('mode')).lower() == 'pagebreak'

            def write_part(index):
                dest = out_dir / parts[index]['name']
                return self._write_segment(source, dest, segments[index], consume_breaks=consume,
                                           source_version=version)

            groups = ((part['name'], segment, part['range']) for part, segment in zip(parts, segments, strict=True))
            result = export_parts('word_split', source, version, opts, out_dir, groups, write_part)
            return {**result, 'totalPages': total_pages, 'tableWarning': self._split_warning(parts)}
        except TaskCancelled:
            raise
        except Exception as exc:
            return {'code': -1, 'msg': f'拆分失败：{exc}'}

    def _cut_plan(self, source, opts):
        mode = str(opts.get('mode') or 'range').lower()
        joins = {}
        spans, total_pages = self._page_spans(source, table_checks=joins)
        if mode == 'range':
            start = int(opts.get('startPage') if opts.get('startPage') is not None else 1)
            end = int(opts.get('endPage') if opts.get('endPage') is not None else start)
            if not 1 <= start <= end <= total_pages:
                raise ValueError(f'请按从小到大的顺序填写页码，范围为 1–{total_pages}')
            target_pages = set(range(start, end + 1))
        elif mode == 'custom':
            target_pages = set(self._parse_page_spec(str(opts.get('pageSpec') or ''), total_pages))
        else:
            raise ValueError('未知的切割方式')
        keep = self._indices_for_pages(spans, target_pages)
        if not keep:
            raise ValueError('指定页码范围内没有内容')
        return keep, mode, len(target_pages), total_pages, check_table_cut(joins, keep, spans)

    def word_cut_preview(self, options=None):
        try:
            opts = options if isinstance(options, dict) else {}
            source = self._ensure_word_file(opts.get('filePath', ''))
            version = check_source(source, opts.get('sourceSignature'))
            keep, _, count, total, warning = self._cut_plan(source, opts)
            return {'code': 0, 'dryRun': True, 'totalPages': total, 'selectedPages': count, 'blockCount': len(keep),
                    'tableWarning': warning,
                    'sourceSignature': check_source(source, version),
                    'msg': f'原文档共 {total} 页，选中 {count} 页、{len(keep)} 个内容块。表格会保留标记为重复的表头。'}
        except TaskCancelled:
            raise
        except Exception as exc:
            return {'code': -1, 'msg': f'检查范围失败：{exc}'}

    def word_cut(self, options: Dict = None):
        """Keep full blocks selected by their rendered pages in their original order."""
        try:
            opts = options if isinstance(options, dict) else {}
            source = self._ensure_word_file(opts.get('filePath', ''))
            version = check_source(source, opts.get('sourceSignature'))
            keep, mode, count, total, warning = self._cut_plan(source, opts)
            check_source(source, version)
            path = opts.get('outputPath') or self._compose_output_path(
                opts.get('outputDir', ''), opts.get('outputName', ''), source, mode
            )
            dest = self._write_segment(source, self._resolve_output_path(source, path, mode), keep, source_version=version)
            return {'code': 0, 'msg': f'已保留 {count} 页内容（原文档共 {total} 页）',
                    'output': str(dest), 'totalPages': total, 'selectedPages': count, 'tableWarning': warning}
        except TaskCancelled:
            raise
        except Exception as exc:
            return {'code': -1, 'msg': f'切割失败：{exc}'}

    def word_merge_inspect(self, options: Dict = None):
        """检查合并队列的节和版式，不启动排版软件或生成文件。"""
        try:
            return inspect_queue(options.get('files') if isinstance(options, dict) else None, self._ensure_word_file)
        except TaskCancelled:
            raise
        except Exception as exc:
            return {'code': -1, 'msg': f'版式检查失败：{exc}'}

    def word_merge(self, options: Dict = None):
        '''按队列顺序合并 Word，以首份文档为模板。'''
        try:
            opts = options if isinstance(options, dict) else {}
            files = opts.get('files', [])
            if not isinstance(files, (list, tuple)):
                raise ValueError('参数格式错误')
            page_break = bool(opts.get('pageBreak', True))

            paths: List[Path] = []
            for item in files:
                path = item.get('path', '') if isinstance(item, dict) else str(item)
                paths.append(self._ensure_word_file(path))

            if len(paths) < 2:
                raise ValueError('请至少选择 2 个 Word 文件')

            if 'mergeSignatures' in opts:
                verify_queue(paths, opts['mergeSignatures'])

            output_path = opts.get('outputPath') or self._compose_output_path(
                opts.get('outputDir', ''), opts.get('outputName', ''), paths[0], 'merged'
            )
            dest = self._resolve_output_path(paths[0], output_path, 'merged')

            master = Document(str(paths[0]))
            composer = Composer(master)
            for extra in iter_progress(paths[1:], '正在合并 Word'):
                if page_break:
                    master.add_page_break()
                composer.append(Document(str(extra)))

            def save(target):
                checkpoint()
                composer.save(str(target))
                if 'mergeSignatures' in opts:
                    verify_queue(paths, opts['mergeSignatures'])

            dest = write_output(dest, save)

            return {
                'code': 0,
                'msg': f'合并成功，共 {len(paths)} 个文件',
                'output': str(dest)
            }
        except TaskCancelled:
            raise
        except Exception as exc:
            return {'code': -1, 'msg': f'合并失败：{exc}'}

    @staticmethod
    def _replacement_inputs(options):
        raw = options.get('files') or []
        if not isinstance(raw, (list, tuple)) or not raw:
            raise ValueError('请至少选择 1 个 Word(.docx) 文件')
        return [item.get('path', '') if isinstance(item, dict) else str(item or '') for item in raw]

    def word_batch_replace_preview(self, options=None):
        """Read each document in memory and keep excerpts out of the task history."""
        try:
            opts = options if isinstance(options, dict) else {}
            files = self._replacement_inputs(opts)
            rules = compile_rules(opts)
            items, samples = [], []
            totals = [0] * len(rules)
            for path in files:
                checkpoint()
                try:
                    source = self._ensure_word_file(path)
                    version = check_source(source, None)
                    result = replace_document(Document(str(source)), rules, opts, sample_limit=min(5, 100 - len(samples)))
                    check_source(source, version)
                    for index, hits in enumerate(result['ruleCounts']):
                        totals[index] += hits
                    samples.extend({'source': path, **sample} for sample in result['samples'])
                    items.append({'source': path, 'replaced': result['replaced'], 'sourceSignature': version})
                except TaskCancelled:
                    raise
                except Exception as exc:
                    items.append({'source': path, 'error': str(exc)})
            errors = sum('error' in item for item in items)
            matched = sum(item.get('replaced', 0) > 0 for item in items)
            return {
                'code': 0, 'dryRun': True, 'items': items, 'samples': samples, 'ruleCounts': totals,
                'totalReplaced': sum(totals), 'matchedFiles': matched, 'errorCount': errors,
                'msg': f'{matched} 份文档命中 {sum(totals)} 处，{errors} 份读取失败',
            }
        except TaskCancelled:
            raise
        except Exception as exc:
            return {'code': -1, 'msg': f'替换预览失败：{exc}'}

    def word_batch_replace(self, options: Dict = None):
        """Apply rules to new copies. The task runner handles per-file failure and retry."""
        try:
            opts = options if isinstance(options, dict) else {}
            paths = [self._ensure_word_file(path) for path in self._replacement_inputs(opts)]
            rules = compile_rules(opts)
            out_dir = ensure_output_directory(paths[0], opts.get('outputDir', ''), 'replaced')
            items = []
            for index, source in enumerate(iter_progress(paths, '正在批量替换 Word 文本')):
                item = opts['files'][index]
                version = check_source(source, item.get('sourceSignature') if isinstance(item, dict) else None)
                destination = out_dir / generated_name(source.stem, '_replaced', '.docx')
                with atomic_output(destination) as (temporary, final):
                    shutil.copyfile(source, temporary)
                    document = Document(str(temporary))
                    result = replace_document(document, rules, opts)
                    if result['replaced']:
                        document.save(str(temporary))
                    check_source(source, version)
                items.append({'source': str(source), 'output': str(final), 'replaced': result['replaced']})
            total = sum(item['replaced'] for item in items)
            return {
                'code': 0, 'msg': f'已处理 {len(items)} 个文档，共替换 {total} 处',
                'files': [item['output'] for item in items], 'items': items,
                'totalReplaced': total, 'outputDir': str(out_dir),
            }
        except TaskCancelled:
            raise
        except Exception as exc:
            return {'code': -1, 'msg': f'批量替换失败：{exc}'}
