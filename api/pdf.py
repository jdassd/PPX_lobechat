#!/usr/bin/env python3
# -*- coding: utf-8 -*-
'''
Author: Codex
Date: 2025-07-04
Description: PDF 工具相关 API
'''

import random
from contextlib import ExitStack, closing, contextmanager
from datetime import datetime
from io import BytesIO
from pathlib import Path
from typing import Dict

import fitz  # PyMuPDF
from PIL import Image, ImageEnhance, ImageFilter, ImageOps
from PyPDF2 import PdfReader, PdfWriter
from PyPDF2._encryption import PasswordType
from PyPDF2.errors import WrongPasswordError

from api.core.context import checkpoint, iter_progress, record_inputs, record_item
from api.core.export_resume import export_parts
from api.core.outputs import atomic_output, generated_name, output_asset
from api.core.pdf_extract import export_word, extract_images, extract_text
from api.core.pdf_pages import append_pages, output_stem, parse_page_spec, plan_parts, select_pages, size_limit
from api.core.pdf_redaction import apply_redactions, check_redaction_source, redaction_plan, redaction_preview
from api.core.pdf_render import (
    SourceChangedError,
    add_page_numbers,
    add_watermark,
    check_source,
    checked_output,
    compress_pdf,
    open_document,
    page_thumbnail,
    raster_pixmap,
    write_raster_pdf,
)
from api.utils.caj import caj_to_pdf_bytes
from api.utils.validators import ensure_output_directory


class PDF():
    '''PDF 相关功能'''

    _image_formats = ('png', 'jpg', 'jpeg', 'tiff', 'bmp', 'webp', 'gif', 'svg')
    _raster_image_formats = {
        'png': 'PNG',
        'jpg': 'JPEG',
        'jpeg': 'JPEG',
        'tiff': 'TIFF',
        'bmp': 'BMP',
        'webp': 'WEBP',
        'gif': 'GIF',
    }

    def _ensure_pdf_file(self, file_path: str) -> Path:
        if not file_path:
            raise ValueError('请选择 PDF 文件')
        path = Path(file_path).expanduser()
        if not path.is_file():
            raise FileNotFoundError(f'文件不存在：{path}')
        if path.suffix.lower() != '.pdf':
            raise ValueError('仅支持 PDF 文件')
        return path

    def _destination(self, source: Path, options: Dict, suffix: str) -> Path:
        if options.get('outputPath'):
            return Path(options['outputPath']).expanduser()
        directory = Path(options.get('outputDir') or source.parent).expanduser()
        stem = output_stem(options.get('outputName'), source.stem, marker=f'_{suffix}_{self._timestamp()}')
        return directory / f'{stem}.pdf'

    def _timestamp(self) -> str:
        return datetime.now().strftime('%Y%m%d_%H%M%S')

    @staticmethod
    def _write_pdf(writer, dest, max_bytes=None, *, sources):
        with atomic_output(dest) as (temporary, final):
            with temporary.open('wb') as handle:
                writer.write(handle)
            if max_bytes is not None and temporary.stat().st_size > max_bytes:
                raise ValueError(f'{dest.name} 超出设定大小，未写入该文件')
            for source, expected in sources:
                checkpoint()
                check_source(source, expected)
        return final

    def _read_pdf(self, stream, password: str = '') -> PdfReader:
        """Open a PDF, translating encryption failures into actionable messages."""
        password = str(password or '')
        try:
            # Construct first without a password: PyPDF2 rejects passwords for
            # ordinary, unencrypted documents with "Not encrypted file".
            # PyPDF2 3 copies a path into BytesIO. A seekable handle avoids
            # keeping another copy of large documents alive for every reader.
            reader = PdfReader(stream)
            if reader.is_encrypted:
                # Empty password keeps owner-password-only PDFs readable.
                decrypted = reader.decrypt(password)
                if decrypted == PasswordType.NOT_DECRYPTED:
                    if password:
                        raise ValueError('PDF 密码错误，请检查后重试')
                    raise ValueError('PDF 已加密，请提供打开密码后重试')
            return reader
        except WrongPasswordError as exc:
            if password:
                raise ValueError('PDF 密码错误，请检查后重试') from exc
            raise ValueError('PDF 已加密，请提供打开密码后重试') from exc
        except Exception as exc:
            if 'PyCryptodome is required for AES algorithm' in str(exc):
                raise ValueError('当前运行环境缺少 PyCryptodome，无法读取 AES 加密 PDF，请重新安装应用后重试') from exc
            raise

    def _pil_from_pixmap(self, pixmap: fitz.Pixmap) -> Image.Image:
        if pixmap.alpha:
            pixmap = fitz.Pixmap(pixmap, 0)
        if pixmap.colorspace is not None and pixmap.colorspace.n != 3:
            pixmap = fitz.Pixmap(fitz.csRGB, pixmap)
        return Image.frombytes('RGB', (pixmap.width, pixmap.height), pixmap.samples)

    def _validate_image_export_format(self, value) -> str:
        fmt = str(value or 'png').strip().lower().lstrip('.')
        if fmt not in self._image_formats:
            raise ValueError(f'不支持的图片格式：{fmt}')
        if fmt == 'svg':
            return fmt

        Image.init()
        pil_format = self._raster_image_formats.get(fmt)
        if not pil_format or pil_format not in Image.SAVE:
            raise ValueError(f'当前环境不支持导出 {fmt.upper()} 图片')
        return fmt

    def _apply_scan_effect(self, image: Image.Image, noise_level: float, tilt: bool, texture: bool) -> Image.Image:
        img = image if image.mode == 'RGB' else image.convert('RGB')
        if tilt:
            angle = random.uniform(-1.2, 1.2)
            img = img.rotate(angle, expand=True, fillcolor='#f8f5ed')
        img = ImageEnhance.Color(img).enhance(0.92)
        img = ImageEnhance.Contrast(img).enhance(1.08)
        img = ImageEnhance.Brightness(img).enhance(1.04)
        if noise_level > 0:
            noise = Image.effect_noise(img.size, noise_level * 10)
            noise = noise.filter(ImageFilter.GaussianBlur(1.2))
            noise = ImageOps.colorize(noise, '#f9f6ef', '#dcd7c5')
            img = Image.blend(img, noise, 0.07)
            del noise
        if texture:
            paper = Image.effect_noise(img.size, 2).filter(ImageFilter.GaussianBlur(3))
            paper = ImageOps.colorize(paper, '#fdfbf5', '#f0ebe0')
            img = Image.blend(img, paper, 0.05)
        return img

    def _validate_payload(self, options: Dict) -> Dict:
        if options is None:
            return {}
        if not isinstance(options, dict):
            raise ValueError('参数格式错误')
        return options

    @staticmethod
    def _export_page_files(source, count, options, signature, export_page):
        pages = options.get('_retryPageNumbers')
        if pages is None:
            pages = range(1, count + 1)
        else:
            pages = [int(page) for page in pages]
            if not pages or len(set(pages)) != len(pages) or any(page < 1 or page > count for page in pages):
                raise ValueError('重试页码为空、重复或超出当前文档范围，请重新检查源文件')
        inputs = [f'{source}#page={page}' for page in pages]
        record_inputs(inputs)
        exported, failures, items = [], [], []
        for position, page in enumerate(iter_progress(pages, '正在处理 PDF 页面')):
            identity = inputs[position]
            try:
                check_source(source, signature)
                dest = export_page(page - 1)
                assets = [output_asset(dest)]
                exported.append(str(dest))
                record_item(identity, 'success', outputs=assets, source_signature=signature)
                items.append({'input': identity, 'status': 'success', 'outputs': assets, 'sourceSignature': signature})
            except Exception as exc:
                checkpoint()
                record_item(identity, 'failed', str(exc))
                failures.append({'input': identity, 'page': page, 'error': str(exc), 'errorCode': 'PAGE_EXPORT_FAILED'})
                items.append({'input': identity, 'status': 'failed', 'message': str(exc), 'outputs': []})
                if isinstance(exc, SourceChangedError):
                    break
        message = f'已导出 {len(exported)} 张图片'
        if failures:
            message += f'，{len(pages) - len(exported)} 页未完成。第 {failures[0]["page"]} 页：{failures[0]["error"]}'
        return {
            'code': 0 if exported or not failures else -1, 'msg': message,
            'files': exported, 'inputItems': inputs, 'sourceSignature': signature,
            'failures': failures, 'itemResults': items, 'partial': bool(exported and failures),
        }

    def pdf_convert_to_images(self, options: Dict = None):
        '''PDF 转高清图片。'''
        try:
            opts = self._validate_payload(options)
            source = self._ensure_pdf_file(opts.get('filePath'))
            dpi = int(opts.get('dpi') or 320)
            fmt = self._validate_image_export_format(opts.get('format') or 'png')
            max_pages = int(opts.get('maxPages') or 0)
            signature = check_source(source, opts.get('sourceSignature'))
            with open_document(source, opts.get('password'), require_copy=True) as doc:
                out_dir = ensure_output_directory(source, opts.get('outputDir'), 'images')
                limit = doc.page_count if max_pages <= 0 else min(doc.page_count, max_pages)

                def export_page(index):
                    page = doc.load_page(index)
                    dest = out_dir / generated_name(source.stem, f'_p{index + 1:03}', f'.{fmt}')
                    if fmt == 'svg':
                        content = page.get_svg_image(matrix=fitz.Matrix(dpi / 72, dpi / 72))
                        return checked_output(dest, source, signature, lambda path: path.write_text(content, encoding='utf-8'))
                    with closing(self._pil_from_pixmap(raster_pixmap(page, dpi))) as image:
                        params = {'quality': 95} if fmt in ('jpg', 'jpeg', 'webp') else {}
                        return checked_output(dest, source, signature,
                                              lambda path: image.save(path, format=self._raster_image_formats[fmt], **params))

                result = self._export_page_files(source, limit, opts, signature, export_page)

            return {**result, 'outputDir': str(out_dir)}
        except Exception as exc:
            return {'code': -1, 'msg': f'转换失败：{exc}'}

    def pdf_convert_to_scan(self, options: Dict = None):
        '''模拟扫描效果，导出逐页图片或合成 PDF。'''
        try:
            opts = self._validate_payload(options)
            source = self._ensure_pdf_file(opts.get('filePath'))
            dpi = int(opts.get('dpi') or 220)
            fmt = self._validate_image_export_format(opts.get('format') or 'jpg')
            if fmt == 'svg':
                raise ValueError('仿真扫描需要位图格式，请改用 JPG 或 PNG')
            tilt = bool(opts.get('tilt', True))
            texture = bool(opts.get('texture', True))
            noise = float(opts['noise']) if opts.get('noise') is not None else 6
            signature = check_source(source, opts.get('sourceSignature'))
            with open_document(source, opts.get('password'), require_copy=True) as doc:
                def scan(page):
                    with closing(self._pil_from_pixmap(raster_pixmap(page, dpi))) as image:
                        return self._apply_scan_effect(image, noise, tilt, texture)

                if opts.get('outputType') == 'pdf':
                    dest = self._destination(source, opts, 'scan')

                    def render(index):
                        page = doc.load_page(index)
                        with closing(scan(page)) as image, BytesIO() as data:
                            jpeg = fmt in ('jpg', 'jpeg')
                            image.save(data, format=self._raster_image_formats[fmt], **({'quality': 95} if jpeg else {}))
                            return page.rect, data.getvalue(), 0 if jpeg else image.width * image.height * 3

                    dest = checked_output(dest, source, signature, lambda path: write_raster_pdf(
                        path, doc.page_count, '正在生成仿真扫描 PDF', render,
                    ))
                    return {
                        'code': 0, 'msg': f'已生成 {doc.page_count} 页仿真扫描 PDF',
                        'output': str(dest), 'files': [str(dest)], 'outputDir': str(dest.parent),
                    }
                out_dir = ensure_output_directory(source, opts.get('outputDir'), 'scan')

                def export_page(index):
                    with closing(scan(doc.load_page(index))) as image:
                        dest = out_dir / generated_name(source.stem, f'_scan_{index + 1:03}', f'.{fmt}')
                        params = {'quality': 95} if fmt in ('jpg', 'jpeg') else {}
                        return checked_output(dest, source, signature,
                                              lambda path: image.save(path, format=self._raster_image_formats[fmt], **params))

                result = self._export_page_files(source, doc.page_count, opts, signature, export_page)

            return {**result, 'outputDir': str(out_dir)}
        except Exception as exc:
            return {'code': -1, 'msg': f'生成失败：{exc}'}

    def _merge_sources(self, options, *, handles=None):
        files = options.get('files')
        if not isinstance(files, (list, tuple)) or len(files) < 2:
            raise ValueError('请至少选择 2 个 PDF 文件')
        for index, item in enumerate(iter_progress(files, '正在读取待合并 PDF'), 1):
            entry = item if isinstance(item, dict) else {'path': item}
            source = self._ensure_pdf_file(entry.get('path'))
            password = entry.get('password') or entry.get('sourcePassword') or options.get('password')
            spec = str(entry.get('pageSpec') or '').strip()
            with ExitStack() as active:
                try:
                    signature = check_source(source, entry.get('sourceSignature'))
                    streams = handles if handles is not None else active
                    reader = self._read_pdf(streams.enter_context(source.open('rb')), password)
                    pages = select_pages(len(reader.pages), {'pageMode': 'custom' if spec else 'all', 'pageSpec': spec})
                    check_source(source, signature)
                except Exception as exc:
                    raise ValueError(f'第 {index} 份 {source.name}：{exc}') from exc
                yield source, signature, reader, pages

    @contextmanager
    def _part_plan(self, method, options):
        source = self._ensure_pdf_file(options.get('filePath'))
        signature = check_source(source, options.get('sourceSignature'))
        if method == 'pdf_cut':
            suffix = 'range' if (options.get('mode') or 'range') == 'range' else 'custom'
            destination = self._destination(source, options, suffix)
            stem = destination.stem
        else:
            suffix = 'split' if method == 'pdf_split' else 'cut'
            folder = options.get('outputDir') or source.parent / generated_name(source.stem, f'_{suffix}')
            destination = Path(folder).expanduser()
            stem = output_stem(options.get('outputName'), source.stem)
        with source.open('rb') as stream:
            reader = self._read_pdf(stream, options.get('password'))
            parts = plan_parts(method, reader, options, stem)
            check_source(source, signature)
            yield source, signature, reader, destination, parts

    def pdf_plan_preview(self, options: Dict = None):
        '''只读检查页码、输出分组和文字命中，不创建目录或写文件。'''
        try:
            opts = self._validate_payload(options)
            method = opts.get('method')
            if method == 'pdf_merge':
                rows, sources = [], []
                merged = 0
                with closing(self._merge_sources(opts)) as documents:
                    for source, signature, reader, pages in documents:
                        count = len(pages)
                        sources.append((source, signature))
                        if len(rows) < 100:
                            rows.append({
                                'name': source.name, 'count': count,
                                'detail': f'原 {len(reader.pages)} 页 → 合并后第 {merged + 1}–{merged + count} 页',
                            })
                        merged += count
                signatures = [check_source(source, expected) for source, expected in sources]
                return {
                    'code': 0, 'msg': f'{len(signatures)} 份文件共合并 {merged} 页',
                    'rows': rows, 'rowCount': len(signatures), 'sourceSignatures': signatures,
                }
            if method == 'pdf_secure':
                source = self._ensure_pdf_file(opts.get('filePath'))
                signature = check_redaction_source(source, opts.get('sourceSignature'))
                if 'previewPage' in opts:
                    with open_document(source, opts.get('sourcePassword')) as doc:
                        preview = redaction_preview(doc, opts, signature)
                    check_redaction_source(source, signature)
                    return preview
                with open_document(source, opts.get('sourcePassword'), require_owner=True) as doc:
                    plan = redaction_plan(doc, opts, signature)
                matches = plan.pages
                if not matches:
                    raise ValueError('请先填写需要遮盖的文字或手动框选区域')
                total = sum(marks.count for marks in matches.values())
                rows = []
                for number, marks in matches.items():
                    rows.append({'page': number, 'name': f'第 {number} 页', 'textCount': len(marks.hits),
                                 'detail': f'文字 {len(marks.hits)} 处，手动框选 {len(marks.manual)} 处'})
                    if len(rows) == 100:
                        break
                check_redaction_source(source, signature)
                summary = f'{len(plan.terms)} 个查找词均命中，' if len(plan.terms) > 1 else ''
                return {
                    'code': 0, 'msg': f'{summary}在 {len(matches)} 页找到 {total} 个待遮盖区域',
                    'termStats': plan.stats, 'rows': rows, 'rowCount': len(matches), 'sourceSignature': signature,
                }
            if method not in {'pdf_split', 'pdf_cut', 'pdf_multi_cut'}:
                raise ValueError('该操作不支持 PDF 页面计划')
            with self._part_plan(method, opts) as (_, signature, reader, destination, parts):
                pages = sum(len(part.pages) for part in parts)
                return {
                    'code': 0, 'msg': f'原文档 {len(reader.pages)} 页，计划导出 {len(parts)} 份，共 {pages} 页',
                    'rows': [part.preview() for part in parts[:100]], 'rowCount': len(parts), 'sourceSignature': signature,
                    'suggestedName': destination.name if method == 'pdf_cut' else '',
                }
        except Exception as exc:
            return {'code': -1, 'msg': f'检查失败：{exc}'}

    def pdf_merge(self, options: Dict = None):
        '''按指定顺序和每份文件的选页范围合并，可用文件名创建书签。'''
        try:
            opts = self._validate_payload(options)
            writer = PdfWriter()
            merged = 0
            destination = None
            sources = []
            # The writer can still resolve indirect references during its
            # final sweep. Preview readers can close after each document.
            with ExitStack() as streams, closing(self._merge_sources(opts, handles=streams)) as documents:
                for source, signature, reader, pages in documents:
                    if destination is None:
                        destination = self._destination(source, opts, 'merged')
                    append_pages(writer, reader, pages)
                    # The next reader may reuse an earlier reader's object ID.
                    # Only share cloned resources within the current document.
                    writer.reset_translation(reader)
                    if opts.get('addBookmarks'):
                        writer.add_outline_item(source.stem, merged)
                    merged += len(pages)
                    sources.append((source, signature))
                dest = self._write_pdf(writer, destination, sources=sources)
            return {
                'code': 0, 'msg': f'合并成功，共 {len(opts["files"])} 个文件，合并 {merged} 页',
                'output': str(dest), 'mergedPages': merged,
            }
        except Exception as exc:
            return {'code': -1, 'msg': f'合并失败：{exc}'}

    def _write_parts(self, method, options):
        opts = self._validate_payload(options)
        limit = size_limit(opts) if method == 'pdf_split' and opts.get('splitMode') == 'size' else None
        with self._part_plan(method, opts) as (source, signature, reader, destination, parts):
            def write_part(index):
                part = parts[index]
                writer = PdfWriter()
                append_pages(writer, reader, part.pages)
                target = destination if method == 'pdf_cut' else destination / part.filename
                return self._write_pdf(writer, target, limit, sources=[(source, signature)])

            if method == 'pdf_cut':
                dest = write_part(0)
                return {'code': 0, 'msg': f'已导出 {len(parts[0].pages)} 页', 'output': str(dest)}
            # Keep the page range in task history without copying bookmark text.
            groups = ((part.filename, part.pages, part.preview()['detail'].partition(' · ')[0]) for part in parts)
            return export_parts(method, source, signature, opts, destination, groups, write_part)

    def pdf_split(self, options: Dict = None):
        '''按固定页数、体积、一级书签或指定分割点拆分 PDF。'''
        try:
            return self._write_parts('pdf_split', options)
        except Exception as exc:
            return {'code': -1, 'msg': f'拆分失败：{exc}'}

    def pdf_cut(self, options: Dict = None):
        '''提取所选页面至一份 PDF。'''
        try:
            return self._write_parts('pdf_cut', options)
        except Exception as exc:
            return {'code': -1, 'msg': f'切割失败：{exc}'}

    def pdf_multi_cut(self, options: Dict = None):
        '''按组或逐页导出所选页面。'''
        try:
            return self._write_parts('pdf_multi_cut', options)
        except Exception as exc:
            return {'code': -1, 'msg': f'页码多文件切割失败：{exc}'}

    def pdf_compress(self, options: Dict = None):
        '''保留文字优化 PDF，兼容原有整页图像压缩档位。'''
        try:
            opts = self._validate_payload(options)
            source = self._ensure_pdf_file(opts.get('filePath'))
            return compress_pdf(source, self._destination(source, opts, 'compressed'), opts)
        except Exception as exc:
            return {'code': -1, 'msg': f'压缩失败：{exc}'}

    def pdf_extract_text(self, options: Dict = None):
        try:
            opts = self._validate_payload(options)
            return extract_text(self._ensure_pdf_file(opts.get('filePath')), opts)
        except Exception as exc:
            return {'code': -1, 'msg': f'文本提取失败：{exc}'}

    def pdf_to_word(self, options: Dict = None):
        try:
            opts = self._validate_payload(options)
            return export_word(self._ensure_pdf_file(opts.get('filePath')), opts)
        except Exception as exc:
            return {'code': -1, 'msg': f'转换失败：{exc}'}

    def pdf_extract_images(self, options: Dict = None):
        try:
            opts = self._validate_payload(options)
            fmt = self._validate_image_export_format(opts.get('format') or 'png')
            if fmt == 'svg':
                raise ValueError('内嵌图片不支持导出为 SVG')
            return extract_images(self._ensure_pdf_file(opts.get('filePath')), opts, fmt, self._raster_image_formats[fmt])
        except Exception as exc:
            return {'code': -1, 'msg': f'提取图片失败：{exc}'}

    def pdf_page_preview(self, options: Dict = None):
        '''为当前分页生成缩略图，按需读取全本文档方向。'''
        try:
            opts = self._validate_payload(options)
            source = self._ensure_pdf_file(opts.get('filePath'))
            signature = check_source(source, opts.get('sourceSignature'))
            limit = max(1, min(int(opts.get('limit') or opts.get('maxPages') or 48), 500))
            offset = max(0, int(opts.get('offset') or 0))
            width = max(96, min(int(opts.get('width') or 180), 480))
            pages = []
            with open_document(source, opts.get('password')) as doc:
                total = doc.page_count
                if opts.get('orientationsOnly'):
                    landscape, square = [], []
                    for index in range(total):
                        checkpoint()
                        rect = doc.load_page(index).rect
                        if rect.width > rect.height:
                            landscape.append(index + 1)
                        elif rect.width == rect.height:
                            square.append(index + 1)
                    check_source(source, signature)
                    return {
                        'code': 0, 'pageCount': total, 'sourceSignature': signature,
                        'landscape': landscape, 'square': square,
                    }
                requested = opts.get('pageNumbers')
                indices = ([int(page) - 1 for page in requested[:limit]] if isinstance(requested, list)
                           else range(offset, min(total, offset + limit)))
                for index in indices:
                    if not 0 <= index < total:
                        raise ValueError('预览页码超出范围')
                    pages.append(page_thumbnail(doc.load_page(index), width))
            check_source(source, signature)
            return {
                'code': 0, 'msg': f'已读取 {len(pages)} 页', 'pages': pages,
                'pageCount': total, 'loadedCount': len(pages), 'truncated': total > len(pages),
                'offset': offset, 'hasMore': offset + limit < total, 'sourceSignature': signature,
            }
        except Exception as exc:
            return {'code': -1, 'msg': f'读取页面失败：{exc}'}

    def pdf_page_workbench(self, options: Dict = None):
        '''按当前顺序重排、选页、旋转并添加页码，合并或逐页另存。'''
        try:
            opts = self._validate_payload(options)
            source = self._ensure_pdf_file(opts.get('filePath'))
            signature = check_source(source, opts.get('sourceSignature'))
            dest = self._destination(source, opts, 'pages')
            if dest.resolve() == source.resolve() and not opts.get('separatePages'):
                raise ValueError('输出文件不能覆盖源 PDF')
            with open_document(source, opts.get('password')) as doc:
                total = doc.page_count
                raw_order = opts.get('pageOrder')
                if raw_order is None:
                    raw_order = range(1, total + 1)
                elif not isinstance(raw_order, list):
                    raise ValueError('页面顺序需要页码列表')
                removed = str(opts.get('deletePages') or '').strip()
                delete_pages = set(parse_page_spec(removed, total)) if removed else set()
                order = []
                for value in raw_order:
                    number = int(value)
                    if not 1 <= number <= total:
                        raise ValueError(f'页码超出范围：{number}')
                    if number not in delete_pages:
                        order.append(number)
                if not order:
                    raise ValueError('不能删除全部页面')
                if len(order) != total or any(i != n for i, n in enumerate(order, 1)):
                    # A saved workflow may repeat a page. A shared PDF page
                    # reference would rotate twice or receive multiple numbers.
                    seen, indices = set(), []
                    for number in order:
                        checkpoint()
                        if number in seen:
                            doc.fullcopy_page(number - 1)
                            indices.append(doc.page_count - 1)
                        else:
                            indices.append(number - 1)
                            seen.add(number)
                    doc.select(indices)

                rotations = opts.get('rotations') or {}
                if not isinstance(rotations, dict):
                    raise ValueError('旋转参数需要原始页码与角度的对应关系')
                for index, number in enumerate(order):
                    checkpoint()
                    delta = int(rotations.get(str(number), rotations.get(number, 0)) or 0)
                    if delta % 90:
                        raise ValueError(f'原第 {number} 页旋转角度应为 90 的整数倍')
                    if delta:
                        page = doc.load_page(index)
                        page.set_rotation((page.rotation + delta) % 360)

                if opts.get('addPageNumbers'):
                    add_page_numbers(doc, opts)
                check_source(source, signature)
                if opts.get('separatePages'):
                    width = max(3, len(str(len(order))))
                    # The implicit file prefix contains a timestamp. A retry
                    # belongs to the original set, even on another day.
                    if not opts.get('outputPath') and not str(opts.get('outputName') or '').strip():
                        saved = (opts.get('_retryPartPlan') or {}).get('plan') or {}
                        if saved.get('stem'):
                            dest = dest.with_name(saved['stem'] + '.pdf')

                    def target(index):
                        return dest.with_name(generated_name(dest.stem, f'_part{index + 1:0{width}d}', '.pdf'))

                    def write_part(index):
                        with fitz.open() as part:
                            part.insert_pdf(doc, from_page=index, to_page=index)
                            return checked_output(target(index), source, signature,
                                                  lambda path: part.save(str(path), garbage=3, deflate=True))

                    groups = ((target(index).name, [number], f'原第 {number} 页') for index, number in enumerate(order))
                    result = export_parts('pdf_page_workbench', source, signature, opts, dest.parent,
                                          groups, write_part, stem=dest.stem)
                    return {**result, 'pageCount': len(order), 'pageOrder': order}

                dest = checked_output(dest, source, signature, lambda target: doc.save(
                    str(target), garbage=4, deflate=True, deflate_images=True, deflate_fonts=True,
                ))
            return {
                'code': 0, 'msg': f'页面处理完成，共保留 {len(order)} 页',
                'output': str(dest), 'pageCount': len(order), 'pageOrder': order,
            }
        except Exception as exc:
            return {'code': -1, 'msg': f'页面处理失败：{exc}'}

    def pdf_caj_to_pdf(self, options: Dict = None):
        """Convert CAJ files whose payload embeds a recoverable PDF object stream."""
        try:
            opts = self._validate_payload(options)
            files = opts.get('_retryInputs') or opts.get('files') or []
            if not isinstance(files, list) or not files:
                raise ValueError('请选择 CAJ 文件')
            output_dir = str(opts.get('outputDir') or '').strip()
            if output_dir:
                out_dir = Path(output_dir).expanduser()
                out_dir.mkdir(parents=True, exist_ok=True)
            else:
                out_dir = None

            inputs = [str(item.get('path') if isinstance(item, dict) else item) for item in files]
            record_inputs(inputs)
            converted, failures, items, rows = [], [], [], []
            for source_name in iter_progress(inputs, '正在转换 CAJ 文件'):
                checkpoint()
                source = Path(source_name).expanduser()
                dest = (out_dir or source.parent) / f'{source.stem}.pdf'
                try:
                    if not source.is_file():
                        raise FileNotFoundError(f'文件不存在：{source}')
                    signature = check_source(source, None)
                    payload = caj_to_pdf_bytes(source.read_bytes())
                    try:
                        final = checked_output(dest, source, signature, lambda path, data=payload: path.write_bytes(data))
                    finally:
                        del payload
                    asset = output_asset(final)
                    converted.append(str(final))
                    item = {'source': source_name, 'output': str(final), 'status': 'success'}
                    record_item(source_name, 'success', outputs=[asset])
                    rows.append({'input': source_name, 'status': 'success', 'message': '', 'outputs': [asset]})
                    items.append(item)
                except Exception as exc:
                    checkpoint()
                    error = str(exc)
                    item = {'source': source_name, 'output': '', 'status': 'error', 'error': error}
                    failures.append({'input': source_name, 'error': error})
                    record_item(source_name, 'failed', error)
                    rows.append({'input': source_name, 'status': 'failed', 'message': error, 'outputs': []})
                    items.append(item)
            success_count = len(converted)
            failed_count = len(failures)
            result_directories = {str(Path(path).parent) for path in converted}
            output_location = str(out_dir) if out_dir else next(iter(result_directories), '') if len(result_directories) == 1 else ''
            return {
                'code': 0 if success_count else -1,
                'msg': f'CAJ 转 PDF 完成：{success_count} 个成功，{failed_count} 个失败',
                'files': converted,
                'output': output_location,
                'items': items,
                'successCount': success_count,
                'failedCount': failed_count,
                'failures': failures,
                'partial': bool(success_count and failed_count),
                'inputItems': inputs,
                'itemResults': rows,
            }
        except Exception as exc:
            return {'code': -1, 'msg': f'CAJ 转 PDF 失败：{exc}', 'files': [], 'output': '',
                    'items': [], 'successCount': 0, 'failedCount': 0}

    def pdf_secure(self, options: Dict = None):
        '''添加可见水印，移除指定内容和文档元数据，可另设打开及权限密码。'''
        try:
            opts = self._validate_payload(options)
            source = self._ensure_pdf_file(opts.get('filePath'))
            signature = check_redaction_source(source, opts.get('sourceSignature'))
            dest = self._destination(source, opts, 'secure')
            if dest.resolve() == source.resolve():
                raise ValueError('输出文件不能覆盖源 PDF')

            watermark = str(opts.get('watermarkText') or '').strip()
            opacity = max(0.05, min(float(opts.get('watermarkOpacity') or 0.18), 1.0))
            size = max(8, min(float(opts.get('watermarkSize') or 34), 120))
            angle = int(opts.get('watermarkRotation') or 0)
            if angle not in {0, 90, 180, 270}:
                raise ValueError('水印旋转角度仅支持 0、90、180、270')
            user_password = str(opts.get('userPassword') or '')
            owner_password = str(opts.get('ownerPassword') or '')
            if max(len(user_password), len(owner_password)) > 40:
                raise ValueError('打开密码与所有者密码最多 40 个字符')
            if '\0' in user_password or '\0' in owner_password:
                raise ValueError('密码不能包含空字符')
            # MuPDF stores each UTF-8 password in a 128-byte buffer, including
            # the terminator. Two distinct long passwords can otherwise coincide.
            if any(len(password.encode('utf-8')) > 127 for password in (user_password, owner_password)):
                raise ValueError('打开密码与所有者密码分别最多 127 个 UTF-8 字节，请缩短后重试')
            if owner_password and owner_password == user_password:
                raise ValueError('所有者密码与打开密码需不同，只设置打开密码时请留空所有者密码')
            with open_document(source, opts.get('sourcePassword'), require_owner=True) as doc:
                plan = redaction_plan(doc, opts, signature)
                matches = plan.pages
                redacted_count = sum(marks.count for marks in matches.values())
                if watermark or matches:
                    numbers = range(1, doc.page_count + 1) if watermark else matches
                    for number in iter_progress(numbers, '正在生成安全副本'):
                        page = doc.load_page(number - 1)
                        if number in matches:
                            apply_redactions(page, matches[number])
                        if watermark:
                            add_watermark(page, watermark, opacity, size, angle)

                remove_metadata = bool(opts.get('removeMetadata', True))
                if remove_metadata:
                    # set_metadata({}) ignores direct Info dictionaries in
                    # otherwise readable PDFs. Detach both forms before GC.
                    if doc.xref_get_key(-1, 'Info')[0] != 'null':
                        doc.xref_set_key(-1, 'Info', 'null')
                    doc.del_xml_metadata()

                save_options = {
                    'garbage': 4, 'deflate': True, 'deflate_images': True, 'deflate_fonts': True,
                    'encryption': fitz.PDF_ENCRYPT_NONE,
                }
                if user_password or owner_password:
                    permissions = fitz.PDF_PERM_ACCESSIBILITY
                    if opts.get('allowPrint', True):
                        permissions |= fitz.PDF_PERM_PRINT
                    if opts.get('allowCopy', False):
                        permissions |= fitz.PDF_PERM_COPY
                    save_options.update({
                        'encryption': fitz.PDF_ENCRYPT_AES_256, 'permissions': permissions,
                        'owner_pw': owner_password or user_password, 'user_pw': user_password,
                    })
                page_count = doc.page_count

                def save_copy(target):
                    doc.save(str(target), **save_options)
                    plan.verify_saved(
                        target, page_count, user_password, owner_password,
                        watermark=bool(watermark), remove_metadata=remove_metadata,
                    )

                dest = checked_output(dest, source, signature, save_copy, source_check=check_redaction_source)

            actions = []
            if watermark:
                actions.append('水印')
            if redacted_count:
                actions.append(f'遮盖 {redacted_count} 个区域')
            if user_password or owner_password:
                actions.append('AES-256 加密')
            if remove_metadata:
                actions.append('清除文档属性和文档级 XMP')
            return {
                'code': 0, 'msg': f'安全副本已生成（{"、".join(actions) or "无附加处理"}）',
                'output': str(dest), 'redactedCount': redacted_count,
            }
        except Exception as exc:
            return {'code': -1, 'msg': f'安全处理失败：{exc}'}
