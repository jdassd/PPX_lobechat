#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Offline OCR for images and scanned PDFs."""
from __future__ import annotations

import math
import threading
from pathlib import Path
from typing import Dict, Iterable, List, Sequence

from api.core.context import TaskCancelled, checkpoint, current_context, iter_progress
from api.core.ocr_pdf import existing_text, insert_searchable, recognize_page
from api.core.ocr_review import (
    ANGLES,
    IMAGE_TYPES,
    display_rgb,
    normalized_box,
    output_path,
    parse_pages,
    preview_image,
    reviewed_pages,
    rotation,
    score_of,
    searchable_coordinates,
    threshold,
)
from api.core.ocr_runtime import load_local_ocr
from api.core.ocr_table import checked_tables, export_tables, has_content, reconstruct_table
from api.core.outputs import write_output
from api.core.pdf_render import check_source, open_document
from api.utils.error_handler import api_error, api_success, safe_execute


class OcrMixin:
    """RapidOCR-backed local text recognition with optional searchable PDF output."""

    _ocr_engine = None
    _ocr_lock = threading.Lock()

    @staticmethod
    def _get_ocr_engine():
        # The bridge creates a hosted subclass, while document indexing and PDF
        # conversion call this mixin directly. Share one engine in each process.
        if OcrMixin._ocr_engine is None:
            with OcrMixin._ocr_lock:
                if OcrMixin._ocr_engine is None:
                    OcrMixin._ocr_engine = load_local_ocr()
        return OcrMixin._ocr_engine

    @staticmethod
    def _validate_options(options: Dict | None) -> Dict:
        if not isinstance(options, dict):
            raise ValueError('参数格式错误')
        return options

    @staticmethod
    def _source_path(options: Dict, allowed: Sequence[str]) -> Path:
        raw = options.get('filePath') or options.get('file')
        if isinstance(raw, dict):
            raw = raw.get('path')
        if not raw:
            raise ValueError('请选择源文件')
        source = Path(str(raw)).expanduser().resolve()
        if not source.is_file():
            raise FileNotFoundError(f'文件不存在：{source}')
        if source.suffix.lower() not in allowed:
            raise ValueError(f'不支持的文件格式：{source.suffix or "未知"}')
        return source

    @staticmethod
    def _parse_result(result) -> List[Dict]:
        """Accept the installed RapidOCR output and legacy (rows, elapsed) payloads."""
        texts = getattr(result, 'txts', None)
        parsed = []

        def add(text, box, score):
            if text is not None and str(text).strip():
                parsed.append({'box': normalized_box(box), 'text': str(text), 'score': score_of(score)})

        if texts is not None:
            boxes = getattr(result, 'boxes', None)
            scores = getattr(result, 'scores', None)
            for index, text in enumerate(texts):
                box = boxes[index] if boxes is not None and index < len(boxes) else None
                score = scores[index] if scores is not None and index < len(scores) else 0
                add(text, box, score)
        elif isinstance(result, (tuple, list)) and result:
            def is_row(row):
                if not isinstance(row, (tuple, list)) or len(row) < 2:
                    return False
                value = row[1]
                return isinstance(value, str) or (isinstance(value, (tuple, list)) and value and isinstance(value[0], str))

            rows = result[0] if len(result) == 2 and not is_row(result[0]) else result
            for row in rows or []:
                if not is_row(row):
                    continue
                value = row[1]
                if isinstance(value, (tuple, list)):
                    add(value[0], row[0], value[1] if len(value) > 1 else 0)
                else:
                    add(value, row[0], row[2] if len(row) > 2 else 0)
        return parsed

    @classmethod
    def _recognize(cls, image, correct_line_direction=True) -> List[Dict]:
        engine = cls._get_ocr_engine()
        with cls._ocr_lock:
            checkpoint()
            result = engine(image, use_cls=correct_line_direction)
        return cls._parse_result(result)

    @classmethod
    def _recognize_oriented(cls, image, options):
        from PIL import ImageOps

        auto = bool(options.get('autoRotate'))
        angles = ANGLES if auto else (rotation(options.get('rotation')),)
        cutoff = threshold(options)
        best = None
        oriented = ImageOps.exif_transpose(image)
        if oriented.mode != 'RGB':
            rgb = display_rgb(oriented)
            oriented.close()
            oriented = rgb
        with oriented:
            for angle in angles:
                checkpoint()
                working = oriented.rotate(angle, expand=True) if angle else oriented
                try:
                    # Per-line rotation would conceal an upside-down page during scoring.
                    lines = cls._recognize(working, correct_line_direction=not auto)
                    score = 0.0
                    for line in lines:
                        box = line.get('box')
                        horizontal = 1
                        if box:
                            xs, ys = zip(*box, strict=False)
                            horizontal = min(1, (max(xs) - min(xs)) / max(1, max(ys) - min(ys)))
                        score += len(line['text']) * score_of(line.get('score')) ** 2 * horizontal
                    if best is None or score > best[0]:
                        best = score, angle, working.size, lines
                finally:
                    if working is not oriented:
                        working.close()
        _, angle, size, lines = best
        for line in lines:
            line['lowConfidence'] = score_of(line.get('score')) < cutoff
        return lines, angle, size

    @staticmethod
    def _summary(lines: Iterable[Dict]) -> Dict:
        rows = list(lines)
        scores = [line['score'] for line in rows if line.get('score') is not None]
        return {
            'lineCount': len(rows), 'confidenceSampleCount': len(scores),
            'averageConfidence': round(sum(scores) / len(scores), 4) if scores else 0,
            'lowConfidenceCount': sum(bool(row.get('lowConfidence')) for row in rows),
            'pendingReviewCount': sum(bool(row.get('lowConfidence') and not row.get('reviewed')) for row in rows),
        }

    @staticmethod
    def _save(options):
        return bool(options.get('saveFile', True)) and not options.get('dryRun')

    @staticmethod
    def _dpi(options):
        value = float(options.get('dpi') or 220)
        if not math.isfinite(value):
            raise ValueError('扫描清晰度必须是有限数值')
        return max(120, min(400, int(value)))

    @classmethod
    def _recognize_image(cls, source, options):
        from PIL import Image

        with Image.open(source) as image:
            lines, angle, size = cls._recognize_oriented(image, options)
        return {'page': 1, 'lines': lines, 'rotation': angle, 'width': size[0], 'height': size[1], 'embedded': False}

    @safe_execute
    def ocr_page_preview(self, options=None):
        """Render a single corrected page for visual verification, without running OCR."""
        opts = self._validate_options(options)
        source = self._source_path(opts, (*IMAGE_TYPES, '.pdf'))
        return api_success('原图预览已生成', **preview_image(source, opts))

    @safe_execute
    def ocr_image(self, options=None):
        opts = self._validate_options(options)
        source = self._source_path(opts, IMAGE_TYPES)
        version = check_source(source, opts.get('sourceVersion'))
        reviewed = reviewed_pages(opts, [0])
        if reviewed and reviewed[0].get('embedded'):
            raise ValueError('图片校对数据无效')
        item = reviewed[0] if reviewed else self._recognize_image(source, opts)
        text = '\n'.join(line['text'] for line in item['lines'])
        check_source(source, version)
        output = ''
        save = self._save(opts)
        if save:
            if not text.strip():
                raise ValueError('没有可导出的文字，请检查原图、方向和校对内容')
            target = output_path(source, opts, 'ocr', '.txt')
            output = str(write_output(target, lambda path: path.write_text(text, encoding='utf-8')))
        # The editor keeps its own copy. Task results are retained in history,
        # so a reviewed export must not echo the corrections into that history.
        content = {} if reviewed and save else {'text': text, 'preview': text[:4000], **item}
        return api_success(
            '已导出校对文本' if reviewed else 'OCR 识别完成', output=output, outputs=[output] if output else [],
            dryRun=not save, sourceVersion=version, pageCount=1, **content, **self._summary(item['lines']),
        )

    @safe_execute
    def ocr_pdf(self, options=None):
        opts = self._validate_options(options)
        source = self._source_path(opts, ('.pdf',))
        version = check_source(source, opts.get('sourceVersion'))
        dpi = self._dpi(opts)
        mode = str(opts.get('outputMode') or 'both').strip().lower()
        if mode not in {'text', 'searchable_pdf', 'both'}:
            raise ValueError('输出模式仅支持 text、searchable_pdf 或 both')
        save = self._save(opts)
        searchable = save and mode in {'searchable_pdf', 'both'}
        items, reused, empty, overlaps, omitted_pages = [], [], [], [], []
        written = omitted = 0
        with open_document(source, opts.get('password'), require_copy=True) as document:
            encryption = document.metadata.get('encryption')
            permissions = document.permissions
            pages = parse_pages(opts.get('pageSpec'), document.page_count)
            reviewed = reviewed_pages(opts, pages)
            for position, number in enumerate(iter_progress(pages, '正在导出校对结果' if reviewed else '正在识别 PDF 页面')):
                page = document[number]
                item = reviewed[position] if reviewed else None
                if (item and item.get('embedded')) or (item is None and opts.get('reuseTextLayer')):
                    item = existing_text(page)
                    if item:
                        reused.append(number + 1)
                    elif reviewed:
                        raise ValueError(f'第 {number + 1} 页的文字层已发生变化，请重新识别')
                if item is None:
                    item = recognize_page(page, dpi, opts, self._recognize_oriented)
                items.append(item)
                if not item['lines']:
                    empty.append(number + 1)
                elif not item['embedded']:
                    if mode != 'text' and not opts.get('reuseTextLayer') and page.get_text('text').strip():
                        overlaps.append(number + 1)
                    if searchable:
                        overlay = searchable_coordinates(
                            item, math.ceil(page.rect.width * dpi / 72), math.ceil(page.rect.height * dpi / 72)
                        )
                        added, failed = insert_searchable(page, overlay)
                        written += added
                        omitted += failed
                        if failed:
                            omitted_pages.append(number + 1)
            check_source(source, version)
            if save and len(empty) == len(items):
                raise ValueError('所选页面没有可导出的文字，请检查页码、方向和清晰度')
            if searchable and reviewed and mode == 'searchable_pdf' and omitted:
                pages_description = '、'.join(map(str, omitted_pages[:10]))
                raise ValueError(f'第 {pages_description} 页等共 {omitted} 行校对文字无法写入文字层，未生成 PDF。'
                                 '请改选“仅文本”或“文本和可搜索 PDF”以保留完整校对文字')
            if searchable and mode == 'searchable_pdf' and not written and not reused:
                raise ValueError('未能写入可搜索文字层，请选择仅文本导出或重新识别')
            text = '\n\n'.join(
                f'--- 第 {item["page"]} 页 ---\n' + '\n'.join(line['text'] for line in item['lines'])
                for item in items
            )
            outputs, text_output, pdf_output = [], '', ''
            if save and mode in {'text', 'both'}:
                target = output_path(source, opts, 'ocr', '.txt')
                text_output = str(write_output(target, lambda path: path.write_text(text, encoding='utf-8')))
                outputs.append(text_output)
            if searchable:
                # Save a new document from the original so outlines and non-selected pages remain intact.
                import fitz

                target = output_path(source, opts, 'searchable', '.pdf')

                def save_searchable(path):
                    check_source(source, version)
                    document.save(str(path), garbage=4, deflate=True, encryption=fitz.PDF_ENCRYPT_KEEP)
                    checkpoint()
                    if encryption:
                        with open_document(path, opts.get('password'), require_copy=True) as saved:
                            if saved.metadata.get('encryption') != encryption or saved.permissions != permissions:
                                raise ValueError('可搜索 PDF 未保留原文件的加密或权限设置，已停止导出')
                    check_source(source, version)

                try:
                    if not written and not reused:
                        raise ValueError('未能写入可搜索文字层')
                    pdf_output = str(write_output(target, save_searchable))
                except TaskCancelled:
                    raise
                except Exception as exc:
                    if not text_output:
                        raise
                    return api_error(f'已保存完整文本到 {text_output}。PDF 未生成，{exc}',
                                     output=text_output, outputs=outputs, textOutput=text_output, pdfOutput='',
                                     sourceEncrypted=bool(encryption), writtenLines=0,
                                     omittedLines=omitted, omittedPages=omitted_pages)
                outputs.append(pdf_output)
            summary = self._summary(line for item in items for line in item['lines'])
            # Only the live editor's direct, non-saving preview may see
            # protected text. A queued dry run still has a durable history.
            private = encryption and (save or current_context() is not None)
            content = {} if private or (reviewed and save) else {'preview': text[:4000], 'pages': items}
            return api_success(
                'PDF 校对结果已导出' if reviewed else 'PDF OCR 完成',
                output=pdf_output or text_output, outputs=outputs, textOutput=text_output, pdfOutput=pdf_output,
                dryRun=not save, sourceVersion=version, sourceEncrypted=bool(encryption), pageCount=len(items),
                totalPages=len(document), reusedPages=reused, emptyPages=empty, overlapPages=overlaps,
                writtenLines=written, omittedLines=omitted, omittedPages=omitted_pages, **summary, **content,
            )

    @safe_execute
    def ocr_table(self, options=None):
        """Recognize a grid or export the supplied reviewed rows without re-running OCR."""
        opts = self._validate_options(options)
        source = self._source_path(opts, (*IMAGE_TYPES, '.pdf'))
        version = check_source(source, opts.get('sourceVersion'))
        output_format = str(opts.get('outputFormat') or 'xlsx').strip().lower()
        if output_format not in {'csv', 'xlsx', 'json', 'all'}:
            raise ValueError('输出格式仅支持 csv、xlsx、json 或 all')
        tolerance = float(opts.get('columnTolerance') or 0)
        if not math.isfinite(tolerance):
            raise ValueError('列对齐容差必须是有限数值')
        tolerance = max(0.0, tolerance)
        # Older automation supplied [] to request recognition. An emptied
        # editor with a source version must never trigger a fresh OCR instead.
        reviewed = opts.get('tables') is not None and (opts['tables'] != [] or bool(opts.get('sourceVersion')))
        encrypted = False
        if reviewed:
            expected = None
            if source.suffix.lower() == '.pdf':
                # Legacy reviewed rows may not have a source version. They still
                # require permission to export content from the selected PDF.
                with open_document(source, opts.get('password'), require_copy=True) as document:
                    encrypted = bool(document.metadata.get('encryption'))
                    if opts.get('sourceVersion'):
                        expected = parse_pages(opts.get('pageSpec'), len(document))
            elif opts.get('sourceVersion'):
                expected = [0]
            tables = checked_tables(opts['tables'], expected)
        elif source.suffix.lower() == '.pdf':
            tables = []
            with open_document(source, opts.get('password'), require_copy=True) as document:
                encrypted = bool(document.metadata.get('encryption'))
                pages = parse_pages(opts.get('pageSpec'), document.page_count)
                for index in iter_progress(pages, '正在识别表格'):
                    item = recognize_page(document[index], self._dpi(opts), opts, self._recognize_oriented)
                    tables.append(reconstruct_table(item, tolerance))
        else:
            tables = [reconstruct_table(self._recognize_image(source, opts), tolerance)]

        check_source(source, version)
        summary = {
            'sourceVersion': version, 'pageCount': len(tables), 'rowCount': sum(len(item['rows']) for item in tables),
            'columnCount': max((len(row) for item in tables for row in item['rows']), default=0),
            'unplaced': sum(item.get('unplaced', 0) for item in tables),
            'emptyPages': [item['page'] for item in tables if not has_content(item)],
            'pendingReviewCount': sum(len(item.get('uncertain', [])) for item in tables),
        }
        if encrypted:
            summary['sourceEncrypted'] = True
        if not self._save(opts):
            content = {} if encrypted and current_context() is not None else {'tables': tables, 'preview': tables[:3]}
            return api_success('表格已识别，请核对后导出', dryRun=True, outputs=[], **content, **summary)
        if len(summary['emptyPages']) == len(tables):
            raise ValueError('没有可导出的表格内容，请检查原文件或补充表格后再导出')
        outputs, protected = export_tables(source, opts, tables, output_format)
        summary['markedCells'] = (sum(len(item.get('pendingCells', [])) for item in tables)
                                  if output_format in {'xlsx', 'all'} else 0)
        if not reviewed and not encrypted:
            summary['preview'] = tables[:3]
        return api_success(
            '已导出校对后的表格' if reviewed else '表格识别完成', output=outputs[0], outputs=outputs,
            outputDir=str(Path(outputs[0]).parent), protectedCells=protected, **summary,
        )
