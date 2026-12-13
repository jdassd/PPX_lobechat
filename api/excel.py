#!/usr/bin/env python3
# -*- coding: utf-8 -*-
'''
Author: Codex
Date: 2025-11-11
Description: Excel 工具相关 API
'''

from __future__ import annotations

import hashlib
import json
import math
import re
from collections import defaultdict
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from openpyxl import Workbook, load_workbook
from openpyxl.cell import WriteOnlyCell
from openpyxl.utils.cell import get_column_letter

from api.core.context import TaskCancelled, checkpoint, report_progress
from api.core.excel_cells import (
    close_stream,
    display_value,
    output_value,
    report_cell,
    row_number,
    validate_export_rows,
)
from api.core.excel_compare import Sheet, compare_sheets
from api.core.excel_options import header_row_number
from api.core.excel_profile import profile_column, save_quality_report
from api.core.outputs import generated_name, write_output
from api.utils.validators import ensure_output_directory


class Excel():
    '''Excel 相关功能'''

    _supported_suffix = ('.xlsx', '.xlsm', '.xltx', '.xltm')
    _unsafe_filename_chars = re.compile(r'[<>:"/\\|?*\x00-\x1f]')

    # -------- helpers --------

    def _validate_payload(self, options: Optional[Dict]) -> Dict:
        if options is None:
            return {}
        if not isinstance(options, dict):
            raise ValueError('参数格式错误')
        return options

    def _ensure_excel_file(self, file_path: str) -> Path:
        if not file_path:
            raise ValueError('请选择 Excel 文件')
        path = Path(file_path)
        if not path.is_file():
            raise FileNotFoundError(f'文件不存在：{path}')
        if path.suffix.lower() not in self._supported_suffix:
            raise ValueError('仅支持 .xlsx / .xlsm / .xltx / .xltm 文件')
        return path

    def _load_sheet(self, file_path: Path, sheet_name: Optional[str], options=None, limit=None, offset=0, info=None) -> Tuple[List[str], List[List[Any]], str]:
        options = options or {}
        header_row = header_row_number(options.get('headerRow'))
        policy = options.get('formulaPolicy') or 'preserve'
        if policy not in {'preserve', 'values'}:
            raise ValueError('公式策略必须是 preserve 或 values')
        wb = load_workbook(file_path, read_only=True, data_only=False)
        cached = None
        try:
            # Even a stale preset should let the user select a valid sheet
            # from this workbook without a second pass or a silent fallback.
            if info is not None:
                info.update(
                    sheets=[sheet.title for sheet in wb.worksheets],
                    visibleSheets=[sheet.title for sheet in wb.worksheets if sheet.sheet_state == 'visible'],
                )
            if sheet_name and sheet_name not in wb.sheetnames:
                raise ValueError(f'工作表不存在：{sheet_name}')
            ws = wb[sheet_name] if sheet_name else wb.active
            if not sheet_name and not hasattr(ws, 'iter_rows') and wb.worksheets:
                ws = wb.worksheets[0]
            if not hasattr(ws, 'iter_rows'):
                raise ValueError('请选择含有单元格数据的工作表')
            # The dimension in a third-party XLSX is only a hint. openpyxl's
            # default stream stops at that rectangle, even if more rows follow.
            declared_rows, declared_columns = ws.max_row or 0, ws.max_column or 0
            if declared_columns > 16384 or declared_rows > 1048576:
                raise ValueError('工作表标注的行列数超出 Excel 限制，请先检查源文件')
            ws.reset_dimensions()
            header_cells = next(ws.iter_rows(min_row=header_row, max_row=header_row), None)
            if header_cells is None and header_row > max(1, declared_rows):
                raise ValueError(f'表头行 {header_row} 超出工作表范围')
            labels = []
            for cell in header_cells or ():
                if cell.data_type == 'f' and not isinstance(cell.value, str):
                    raise ValueError(f'表头 {cell.coordinate} 包含数组公式或数据表公式，请改用文字表头')
                labels.append(self._normalize_cell(cell.value))
            # Preserve unnamed columns in existing schemas and signatures.
            labels.extend([''] * max(0, declared_columns - len(labels)))
            header = self._normalize_schema('', '|', labels)
            # A user-approved mapping is positional. Reject a header reshuffle
            # between preview and execution, even when all old names still exist.
            signature = hashlib.sha256(json.dumps([ws.title, header_row, labels], ensure_ascii=False).encode()).hexdigest()
            if options.get('headerSignature') and options['headerSignature'] != signature:
                raise ValueError(f'{file_path.name} 的“{ws.title}”表头已改变，请重新读取并核对字段')
            if info is not None:
                info.update(
                    headerSignature=signature,
                    rowCount=max(0, declared_rows - header_row),
                )
            if limit == 0:
                return header, [], ws.title
            if policy == 'values':
                cached = load_workbook(file_path, read_only=True, data_only=True)
                cached[ws.title].reset_dimensions()
            data_rows = []
            start = header_row + 1 + max(0, offset)
            maximum = min(start + limit - 1, 1048576) if limit is not None else 1048576
            cached_rows = iter(cached[ws.title].iter_rows(min_row=start, max_row=maximum)) if cached else None
            for row_number, row in enumerate(ws.iter_rows(min_row=start, max_row=maximum), start):
                cached_row = next(cached_rows, ()) if cached_rows else ()
                if row_number % 500 == 0:
                    report_progress(row_number - start, max(1, max(declared_rows, row_number) - start), '正在读取表格')
                if all(cell.value is None or cell.value == '' for cell in row):
                    continue
                if any(cell.value not in (None, '') for cell in row[len(header):]):
                    raise ValueError(f'{ws.title} 第 {row_number} 行有数据超出表头范围，请补齐表头后重新读取')
                cells = []
                for index, cell in enumerate(row):
                    value = cell.value
                    kind = cell.data_type
                    if policy == 'values' and kind == 'f':
                        value = cached_row[index].value if index < len(cached_row) else None
                        if value is None:
                            raise ValueError(f'工作表“{ws.title}”的 {cell.coordinate} 没有可读取的公式缓存值，'
                                             '请先用 Excel 或 LibreOffice 计算并保存。若公式结果为空，可改用保留公式')
                        kind = cached_row[index].data_type
                    elif kind == 'f' and not isinstance(value, str):
                        raise ValueError(f'{cell.coordinate} 包含数组公式或数据表公式，请先在 Excel 中计算并选择缓存值策略')
                    address = getattr(cell, 'coordinate', '') or f'{get_column_letter(index + 1)}{row_number}'
                    cells.append({'value': value, 'format': cell.number_format, 'type': kind, 'coordinate': address})
                if cached and all(cell['value'] is None or cell['value'] == '' for cell in cells):
                    continue
                if info is not None:
                    info['rowCount'] = max(info['rowCount'], row_number - header_row)
                data_rows.append(cells)
            return header, data_rows, ws.title
        finally:
            wb.close()
            if cached:
                cached.close()

    def _normalize_cell(self, value: Any) -> str:
        if value is None:
            return ''
        if isinstance(value, (date, datetime)):
            return value.strftime('%Y-%m-%d %H:%M:%S')
        return str(value).strip()

    def _normalize_schema(self, schema_text: str, delimiter: str, header: Sequence[str]) -> List[str]:
        if schema_text and schema_text != (delimiter or '|').join(header):
            chunks = [part.strip() for part in schema_text.split(delimiter or '|')]
            while chunks and not chunks[-1]:
                chunks.pop()
            if chunks:
                # An omitted middle label cannot shift the later data columns.
                header = [chunk or (header[index] if index < len(header) else '') for index, chunk in enumerate(chunks)]
        # Fallback to workbook header
        fallback = [col or f'列{i + 1}' for i, col in enumerate(header)]
        if not fallback:
            fallback = ['列1']
        seen = set()
        unique = []
        for name in fallback:
            base, suffix = name, 2
            while name in seen or name in {'_source', '_cells'}:
                name = f'{base}_{suffix}'
                suffix += 1
            seen.add(name)
            unique.append(name)
        return unique

    def _rows_to_dicts(self, schema: Sequence[str], rows: Iterable[Sequence[Any]], source: str) -> List[Dict[str, Any]]:
        mapped: List[Dict[str, Any]] = []
        for raw in rows:
            row_dict: Dict[str, Any] = {}
            metadata = {}
            for idx, key in enumerate(schema):
                cell = raw[idx] if idx < len(raw) else None
                if isinstance(cell, dict) and 'value' in cell:
                    row_dict[key] = cell['value']
                    metadata[key] = cell
                else:
                    row_dict[key] = cell
            row_dict['_source'] = source
            row_dict['_cells'] = metadata
            mapped.append(row_dict)
        return mapped

    def _ensure_output_dir(self, source: Path, preferred: str, suffix: str) -> Path:
        # 复用通用输出目录创建逻辑，保持与其它模块一致
        return ensure_output_directory(source, preferred, suffix)

    def _write_rows(self, schema: Sequence[str], rows: Iterable[Dict[str, Any]], dest: Path):
        return self._write_sheets(schema, [('Sheet1', rows)], dest)

    def _write_sheets(self, schema, groups, destination):
        workbook = Workbook(write_only=True)
        try:
            for title, rows in groups:
                checkpoint()
                sheet = workbook.create_sheet(title)
                self._write_sheet(sheet, schema, rows)
                sheet.close()
            return write_output(destination, workbook.save)
        finally:
            close_stream(workbook)

    @staticmethod
    def _write_sheet(ws, schema, rows):
        if len(schema) > 16384:
            raise ValueError('输出列数超过 Excel 工作表限制，请先减少字段')
        ws.freeze_panes = 'A2'
        ws.sheet_format.defaultColWidth = 18
        ws.append([report_cell(ws, name, True) for name in schema])
        last_row = 1
        for row_index, row in enumerate(rows, 2):
            checkpoint()
            if row_index > 1048576:
                raise ValueError('输出行数超过 Excel 工作表限制，请先按列拆分或减少输入')
            last_row = row_index
            cells = []
            for column_index, column in enumerate(schema, 1):
                metadata = row.get('_cells', {}).get(column, {})
                value = output_value(row.get(column), metadata, column_index, row_index)
                cell = WriteOnlyCell(ws, value=value)
                if metadata:
                    cell.number_format = metadata.get('format') or 'General'
                    if metadata.get('type') in {'s', 'inlineStr', 'str'}:
                        cell.data_type = 's'
                    elif metadata.get('type') == 'e':
                        cell.data_type = 'e'
                cells.append(cell)
            ws.append(cells)
        if last_row > 1 and schema:
            ws.auto_filter.ref = f'A1:{get_column_letter(len(schema))}{last_row}'

    @staticmethod
    def _sort_key(value):
        if value is None or value == '':
            return (3, '')
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return (0, value)
        if isinstance(value, (date, datetime)):
            return (1, value.isoformat())
        return (2, str(value).casefold())

    def _public_rows(self, rows, output_schema=None, group_by=''):
        # For a group-only export each worksheet starts at row 2. A combined
        # workbook uses the overall order, even when group files are also saved.
        positions = {}
        if output_schema and group_by:
            for group in self._group_records(rows, group_by).values():
                positions.update((id(row), index) for index, row in enumerate(group, 2))
        result = []
        for index, row in enumerate(rows, 2):
            record = {}
            columns = output_schema or [key for key in row if key not in {'_source', '_cells'}]
            for column, key in enumerate(columns, 1):
                metadata = row.get('_cells', {}).get(key, {})
                value = row.get(key)
                if output_schema:
                    value = output_value(value, metadata, column, positions.get(id(row), index))
                if isinstance(value, (date, datetime, time)):
                    value = value.isoformat()
                elif isinstance(value, timedelta):
                    value = str(value)
                record[key] = display_value(value, metadata)
            result.append(record)
        return result

    def _safe_filename_part(self, value: Any, fallback: str, *, marker=False) -> str:
        safe_value = self._unsafe_filename_chars.sub('_', self._normalize_cell(value))
        safe_value = safe_value.strip().rstrip('. ')
        if safe_value in {'', '.', '..'}:
            return fallback
        if marker:
            # Group labels are part of the tail retained when shortening the stem.
            return safe_value.encode('utf-8')[:92].decode('utf-8', 'ignore').rstrip('. ') or fallback
        return safe_value

    @staticmethod
    def _sheet_name(label, taken):
        base = re.sub(r"[\x00-\x1f/\\?*:\[\]]", '_', label).strip(" '") or '未分类'
        if base.casefold() in {'history', '历史记录'}:
            base += '_'
        index = 1
        while True:
            suffix = '' if index == 1 else f'_{index}'
            name = base[:31 - len(suffix)].rstrip(" '") + suffix
            if name.casefold() not in taken:
                taken.add(name.casefold())
                return name
            index += 1

    def _write_groups(self, schema: Sequence[str], grouped: Dict[str, List[Dict[str, Any]]], base_dir: Path, stem: str) -> List[str]:
        base_dir.mkdir(parents=True, exist_ok=True)
        base_dir = base_dir.resolve()
        safe_stem = self._safe_filename_part(stem, '导出')
        used_filenames = set()
        exports: List[str] = []
        for key, rows in grouped.items():
            safe_key = self._safe_filename_part(key, '未分组', marker=True)
            duplicate_index = 1
            while True:
                duplicate_suffix = '' if duplicate_index == 1 else f'_{duplicate_index}'
                unique_key = f'{safe_key[:max(1, 120 - len(duplicate_suffix))]}{duplicate_suffix}'
                filename = generated_name(safe_stem, f'_{unique_key}', '.xlsx')
                if filename.casefold() not in used_filenames:
                    break
                duplicate_index += 1

            dest = (base_dir / filename).resolve()
            try:
                dest.relative_to(base_dir)
            except ValueError as exc:
                raise ValueError('分组导出路径无效') from exc
            dest = self._write_rows(schema, rows, dest)
            used_filenames.add(filename.casefold())
            exports.append(str(dest))
        return exports

    def _write_chart_json(self, chart: Dict[str, Any], output_dir: Path, stem: str) -> str:
        json_path = output_dir / generated_name(stem, '_chart', '.json')
        json_path = write_output(json_path, lambda target: target.write_text(json.dumps(chart, ensure_ascii=False, indent=2), encoding='utf-8'))
        return str(json_path)

    def _build_chart(self, groups: Dict[str, List[Dict[str, Any]]]) -> Dict[str, Any]:
        labels: List[str] = []
        values: List[int] = []
        for key, rows in groups.items():
            labels.append(key or '未分组')
            values.append(len(rows))
        return {
            'labels': labels,
            'datasets': [
                {
                    'label': '分组数量',
                    'data': values
                }
            ],
            'generatedAt': datetime.now().strftime('%Y-%m-%d %H:%M:%S')
        }

    def _preview_data(self, opts, info=None):
        """Keep typed records private until sample transformations have finished."""
        source = self._ensure_excel_file(opts.get('filePath', ''))
        if info is None:
            info = {}
        delimiter = opts.get('delimiter') or '|'
        limit = 0 if opts.get('headerOnly') else max(1, min(int(opts.get('limit') or 30), 200))
        offset = max(0, int(opts.get('offset') or 0))
        header, data_rows, active_sheet = self._load_sheet(source, opts.get('sheetName'), opts, limit=limit, offset=offset, info=info)
        schema = self._normalize_schema(opts.get('schemaText', ''), delimiter, header)
        rows = self._rows_to_dicts(schema, data_rows, active_sheet)
        return {
            'code': 0,
            'msg': '解析完成',
            'schema': schema,
            'sourceSchema': header,
            'headerSignature': info['headerSignature'],
            'schemaText': delimiter.join(schema),
            'delimiter': delimiter,
            'rowCount': info['rowCount'],
            'rowCountEstimated': True,
            'offset': offset,
            'limit': limit,
            'hasMore': offset + limit < info['rowCount'],
            'formulaPolicy': opts.get('formulaPolicy') or 'preserve',
            'sheet': active_sheet,
            'sheets': info['sheets'],
            'visibleSheets': info['visibleSheets'],
            'sample': self._public_rows(rows),
            'cellTypes': [{key: value.get('type') for key, value in row.get('_cells', {}).items()} for row in rows],
            'formulaRule': 'preserve 保留本行相对引用并随排序平移；values 使用 Excel 上次保存的缓存值，不重新计算公式。输出为新 xlsx 数据表，不包含宏。'
        }, rows

    def excel_preview(self, options: Dict = None):
        '''读取 Excel 表头与样例数据'''
        info = {}
        try:
            result, _ = self._preview_data(self._validate_payload(options), info)
            return result
        except TaskCancelled:
            raise
        except Exception as exc:
            return {'code': -1, 'msg': f'解析失败：{exc}', 'sheets': info.get('sheets', []),
                    'visibleSheets': info.get('visibleSheets', [])}

    def excel_process(self, options: Dict = None):
        '''执行分组、排序与导出'''
        try:
            opts = self._validate_payload(options)
            source = self._ensure_excel_file(opts.get('filePath', ''))
            sheet_name = opts.get('sheetName')
            delimiter = opts.get('delimiter') or '|'
            schema_text = opts.get('schemaText', '')
            group_by = opts.get('groupBy') or ''
            sort_by = opts.get('sortBy') or ''
            sort_order = (opts.get('sortOrder') or 'asc').lower()
            export_groups = bool(opts.get('exportGroups', True))
            export_json = bool(opts.get('exportJson', True))
            export_combined = bool(opts.get('exportCombined', False))

            header, data_rows, active_sheet = self._load_sheet(source, sheet_name, opts)
            schema = self._normalize_schema(schema_text, delimiter, header)
            records = self._rows_to_dicts(schema, data_rows, active_sheet)

            merge_files = opts.get('mergeFiles') or []
            if merge_files:
                merged = self._load_merge_tables(schema, merge_files, opts)
                records.extend(merged)

            source_rows = len(records)
            records = self._process_records(records, schema, opts)
            grouped = self._group_records(records, group_by)
            if export_combined:
                validate_export_rows(schema, records)
            elif group_by and export_groups:
                for group in grouped.values():
                    validate_export_rows(schema, group)
            sample = self._public_rows(records[:30], schema if export_combined or (group_by and export_groups) else None,
                                       '' if export_combined else group_by)
            output_dir = self._ensure_output_dir(source, opts.get('outputDir', ''), 'excel')
            chart = self._build_chart(grouped) if group_by else {}
            group_files: List[str] = []
            if group_by and export_groups:
                group_dir = output_dir / 'groups'
                group_dir.mkdir(parents=True, exist_ok=True)
                group_files = self._write_groups(schema, grouped, group_dir, source.stem)

            json_path = ''
            if group_by and export_json and chart:
                json_path = self._write_chart_json(chart, output_dir, source.stem)

            combined_path = ''
            if export_combined:
                combined_path = str(output_dir / generated_name(source.stem, '_combined', '.xlsx'))
                combined_path = str(self._write_rows(schema, records, Path(combined_path)))

            summary = {
                'sourceRows': source_rows,
                'totalRows': len(records),
                'removedDuplicates': source_rows - len(records),
                'groupBy': group_by,
                'groupCount': len(grouped) if group_by else 0,
                'sortBy': sort_by,
                'sortOrder': sort_order,
                'sortLevels': opts.get('sortLevels') or [],
                'deduplicateKeep': opts.get('deduplicateKeep') or 'first',
            }

            return {
                'code': 0,
                'msg': 'Excel 处理完成',
                'summary': summary,
                'schema': schema,
                'groups': [{'key': key, 'count': len(val)} for key, val in grouped.items()] if group_by else [],
                'groupFiles': group_files,
                'jsonPath': json_path,
                'chart': chart,
                'combinedPath': combined_path,
                'outputDir': str(output_dir),
                'sample': sample,
                'formulaPolicy': opts.get('formulaPolicy') or 'preserve'
            }
        except TaskCancelled:
            raise
        except Exception as exc:
            return {'code': -1, 'msg': f'处理失败：{exc}'}

    @staticmethod
    def _duplicate_key(value, kind, ignore_case):
        if value is None or value == '':
            return ('blank', '')
        if type(value) in (int, float):
            return ('number', value)
        if isinstance(value, str):
            return (kind if kind in {'f', 'e'} else 'text', value.casefold() if ignore_case else value)
        return (type(value), value)

    @staticmethod
    def _clean_records(records, options, duplicate_pairs=None):
        """Trim before evaluating keys. Keep decisions refer to input order, before sorting."""
        cleaned, seen = [], {}
        keys = options.get('deduplicateColumns') or []
        keep = options.get('deduplicateKeep') or 'first'
        if keep not in ('first', 'last'):
            raise ValueError('去重保留方式必须是 first 或 last')
        ignore_case = bool(options.get('deduplicateIgnoreCase'))
        ignore_blank = bool(options.get('deduplicateIgnoreBlank'))
        for record in (reversed(records) if keep == 'last' else records):
            checkpoint()
            row = dict(record)
            metadata = row.get('_cells', {})
            if options.get('trimText'):
                for key, value in row.items():
                    if key not in {'_source', '_cells'} and isinstance(value, str) and metadata.get(key, {}).get('type') != 'f':
                        row[key] = value.strip()
            if keys and not (ignore_blank and any(row.get(key) is None or not str(row[key]).strip() for key in keys)):
                signature = tuple(
                    Excel._duplicate_key(row.get(key), metadata.get(key, {}).get('type'), ignore_case)
                    for key in keys
                )
                if signature in seen:
                    if duplicate_pairs is not None:
                        duplicate_pairs.append({'removed': row_number(row), 'kept': seen[signature]})
                    continue
                seen[signature] = row_number(row) if duplicate_pairs is not None else None
            cleaned.append(row)
        if keep == 'last':
            cleaned.reverse()
            if duplicate_pairs is not None:
                duplicate_pairs.reverse()
        return cleaned

    def _process_records(self, records, schema, options, duplicate_pairs=None):
        """The same typed transformation is used for samples and complete exports."""
        keys = options.get('deduplicateColumns') or []
        if not isinstance(keys, (list, tuple)) or any(not isinstance(key, str) for key in keys):
            raise ValueError('去重字段必须是字段名称列表')
        if any(key not in schema for key in keys):
            raise ValueError('去重字段不存在，请重新选择字段')
        for field, label in [('sortBy', '排序'), ('groupBy', '分组')]:
            if options.get(field) and options[field] not in schema:
                raise ValueError(f'{label}字段不存在：{options[field]}')
        order = str(options.get('sortOrder') or 'asc').lower()
        if order not in {'asc', 'desc'}:
            raise ValueError('排序方向必须是 asc 或 desc')
        sort_by = options.get('sortBy')
        extra_levels = options.get('sortLevels') or []
        if not isinstance(extra_levels, list) or (extra_levels and not sort_by):
            raise ValueError('请先设置首个排序字段，再添加次级排序列表')
        levels = [(sort_by, order)] if sort_by else []
        used = {sort_by}
        for level in extra_levels:
            column = level.get('field') if isinstance(level, dict) else None
            if not isinstance(column, str) or column not in schema or column in used:
                raise ValueError('请检查次级排序字段是否存在、完整且不重复')
            direction = level.get('order', 'asc')
            if direction not in ('asc', 'desc'):
                raise ValueError('排序方向必须是 asc 或 desc')
            levels.append((column, direction))
            used.add(column)
        rows = self._clean_records(records, options, duplicate_pairs)
        # Python's stable sort keeps lower-priority keys in order, including ties and blanks.
        for column, direction in reversed(levels):
            checkpoint()
            nonempty, empty = [], []
            for row in rows:
                (empty if row.get(column) is None or row[column] == '' else nonempty).append(row)
            nonempty.sort(key=lambda row, name=column: self._sort_key(row[name]), reverse=direction == 'desc')
            rows = nonempty + empty
        return rows

    def excel_process_preview(self, options=None):
        """Bounded before/after sample; never runs the export or scans the full sheet."""
        try:
            opts = self._validate_payload(options)
            preview, records = self._preview_data({**opts, 'limit': max(1, min(100, int(opts.get('limit') or 30)))})
            duplicate_pairs = []
            after = self._process_records(records, preview['schema'], opts, duplicate_pairs)
            combined = opts.get('exportCombined')
            export_excel = combined or (opts.get('groupBy') and opts.get('exportGroups', True))
            if export_excel:
                validate_export_rows(preview['schema'], after)
            output_sample = self._public_rows(after, preview['schema'] if export_excel else None,
                                               '' if combined else opts.get('groupBy'))
            message = f'仅比较主文件的 {len(records)} 行样本，完整排序、去重与分组将在执行时进行'
            if opts.get('mergeFiles'):
                message += '。样本不包含附加分表，附加分表会在完整执行时合并'
            if export_excel and any('f' in types.values() for types in preview['cellTypes']):
                scope = '合并主表' if combined else '各分组'
                message += f'。处理后公式按样本在{scope}中的位置平移，完整导出时以实际行号为准'
            return {**preview, 'before': preview['sample'], 'after': output_sample,
                    'sampleOnly': True, 'sampleRows': len(records), 'sampleRemovedDuplicates': len(records) - len(after),
                    'duplicatePairs': duplicate_pairs, 'beforeRowNumbers': [row_number(row) for row in records],
                    'afterRowNumbers': [row_number(row) for row in after], 'includesMergeFiles': False, 'msg': message}
        except TaskCancelled:
            raise
        except Exception as exc:
            return {'code': -1, 'msg': f'样本比较失败：{exc}'}

    def excel_merge_tables_preview(self, options: Dict = None):
        """Use the same append and deduplication rules without allocating any output."""
        return self._merge_tables(options, preview=True)

    def excel_merge_tables(self, options: Dict = None):
        return self._merge_tables(options, preview=False)

    def _merge_tables(self, options, *, preview):
        try:
            opts = self._validate_payload(options)
            tables = opts.get('tables') or []
            if not isinstance(tables, list) or not tables or not all(isinstance(table, dict) for table in tables):
                raise ValueError('请至少选择一个分表文件')
            first = tables[0]
            schema_text = opts.get('schemaText', '')
            delimiter = opts.get('delimiter') or '|'

            first_path = self._ensure_excel_file(first.get('path', ''))
            mode = opts.get('schemaMode') or 'first'
            if mode == 'first':
                header, _, _ = self._load_sheet(first_path, first.get('sheet'), self._table_options(opts, first), limit=0)
                schema = self._normalize_schema(schema_text, delimiter, header)
                merged = self._load_merge_tables(schema, tables, opts)
            elif mode == 'union':
                if schema_text or opts.get('fieldMapping') or any(table.get('fieldMapping') for table in tables):
                    raise ValueError('按全部列名合并时不能同时设置自定义字段或手工映射')
                schema, merged = self._load_union_tables(tables, opts)
            else:
                raise ValueError('请选择按首表字段或全部列名合并')
            source_rows = len(merged)
            merged = self._process_records(merged, schema, opts)
            validate_export_rows(schema, merged)
            summary = {
                'code': 0, 'rows': len(merged), 'sourceRows': source_rows,
                'removedDuplicates': source_rows - len(merged), 'schemaMode': mode, 'schema': schema,
                'sortBy': opts.get('sortBy') or '', 'sortOrder': (opts.get('sortOrder') or 'asc').lower(),
                'sortLevels': opts.get('sortLevels') or [],
            }
            if preview:
                return {**summary, 'dryRun': True, 'msg': f'预计合并 {len(tables)} 个分表，输出 {len(merged)} 行',
                        'sample': self._public_rows(merged[:30], schema)}
            output_dir = self._ensure_output_dir(first_path, opts.get('outputDir', ''), 'merged')
            filename = opts.get('outputName') or f'merged_{datetime.now().strftime("%Y%m%d_%H%M%S")}.xlsx'
            if any(char in filename for char in '/\\:') or filename in {'.', '..'}:
                raise ValueError('合并文件名不能包含目录或路径分隔符')
            dest = output_dir / (filename if filename.lower().endswith('.xlsx') else f'{filename}.xlsx')
            dest = self._write_rows(schema, merged, dest)

            return {**summary, 'msg': f'已合并 {len(tables)} 个分表，输出 {len(merged)} 行', 'output': str(dest)}
        except TaskCancelled:
            raise
        except Exception as exc:
            return {'code': -1, 'msg': f'合并失败：{exc}'}

    def excel_column_profile(self, options: Dict = None):
        """统计所选字段的空值、错误、不同值及只出现一次的值。"""
        try:
            opts = self._validate_payload(options)
            source = self._ensure_excel_file(opts.get('filePath', ''))
            header, data_rows, sheet = self._load_sheet(source, opts.get('sheetName'), opts)
            schema = self._normalize_schema(opts.get('schemaText', ''), opts.get('delimiter') or '|', header)
            selected = opts.get('columns') or schema
            if not isinstance(selected, (list, tuple)) or any(not isinstance(field, str) for field in selected):
                raise ValueError('质检字段必须是字段名称列表')
            columns = list(dict.fromkeys(selected))
            indices = {field: index for index, field in enumerate(schema, 1)}
            for column in columns:
                if column not in indices:
                    raise ValueError(f'质检字段“{column}”不存在，请重新选择')
            records = self._rows_to_dicts(schema, data_rows, sheet)
            profiles = [profile_column(records, column, indices[column]) for column in columns]
            summary = {
                'sheet': sheet, 'totalRows': len(records), 'columns': len(columns),
                'headerRow': header_row_number(opts.get('headerRow')),
                'formulaPolicy': opts.get('formulaPolicy') or 'preserve',
                'errorCount': sum(profile['errors'] for profile in profiles),
                'blankCount': sum(profile['blanks'] for profile in profiles),
                'spaceCount': sum(profile['spaces'] for profile in profiles),
            }
            return {'code': 0, 'msg': '列分析完成', 'summary': summary, 'profiles': profiles}
        except TaskCancelled:
            raise
        except Exception as exc:
            return {'code': -1, 'msg': f'分析失败：{exc}'}

    def excel_quality_report(self, options: Dict = None):
        """用完整数据重新核对并生成可筛选的质量报告。"""
        try:
            opts = self._validate_payload(options)
            source = self._ensure_excel_file(opts.get('filePath', ''))
            threshold = float(opts['blankRatioThreshold']) if opts.get('blankRatioThreshold') is not None else 0.1
            if not math.isfinite(threshold) or not 0 <= threshold <= 1:
                raise ValueError('空值比例阈值必须在 0 到 1 之间')
            profile = self.excel_column_profile(opts)
            if profile.get('code') != 0:
                raise ValueError(profile.get('msg') or '列分析失败')
            output_dir = self._ensure_output_dir(source, opts.get('outputDir', ''), 'quality')
            filename = str(opts.get('outputName') or generated_name(source.stem, '_quality_report', '.xlsx'))
            if not filename.lower().endswith('.xlsx'):
                filename += '.xlsx'
            dest, count = save_quality_report(output_dir / Path(filename).name, source, profile['summary'],
                                              profile['profiles'], threshold)
            return {
                **profile, 'msg': f'数据质量报告已生成，发现 {count} 项提示',
                'output': str(dest), 'outputDir': str(output_dir), 'issueCount': count,
            }
        except TaskCancelled:
            raise
        except Exception as exc:
            return {'code': -1, 'msg': f'生成质量报告失败：{exc}'}

    def _split_groups(self, opts):
        source = self._ensure_excel_file(opts.get('filePath', ''))
        column = opts.get('column') or opts.get('groupBy')
        if not column:
            raise ValueError('请选择需要拆分的列')
        target = opts.get('splitTarget') or 'workbooks'
        if target not in ('workbooks', 'sheets'):
            raise ValueError('拆分目标必须是多个工作簿或一个工作簿内的多张工作表')
        header, data_rows, sheet = self._load_sheet(source, opts.get('sheetName'), opts)
        schema = self._normalize_schema(opts.get('schemaText', ''), opts.get('delimiter') or '|', header)
        if column not in schema:
            raise ValueError(f'列不存在：{column}')
        records = self._rows_to_dicts(schema, data_rows, sheet)
        limit = int(opts.get('limit') or 0)
        minimum = int(opts.get('minRows') or 1)
        if limit < 0 or minimum < 1:
            raise ValueError('最多分组不能为负，最少行数应大于 0')
        grouped = self._group_records(records, column, opts.get('emptyLabel') or '未分类')
        prefix = self._safe_filename_part(column, 'column')
        selected, skipped, used = [], [], set()
        output_rows = 0
        for label, rows in sorted(grouped.items(), key=lambda item: len(item[1]), reverse=True):
            checkpoint()
            if len(rows) < minimum or (limit and len(selected) >= limit):
                if len(skipped) < 100:
                    skipped.append({'label': label, 'rows': len(rows), 'reason': '不足最少行数' if len(rows) < minimum else '超过分组上限'})
                continue
            if target == 'sheets':
                name = self._sheet_name(label, used)
            else:
                safe = self._safe_filename_part(''.join(ch if ch.isalnum() else '_' for ch in label), 'group', marker=True)
                name, index = generated_name(prefix, f'_{safe}', '.xlsx'), 2
                while name.casefold() in used:
                    name = generated_name(prefix, f'_{safe}_{index}', '.xlsx')
                    index += 1
                used.add(name.casefold())
            validate_export_rows(schema, rows)
            selected.append((label, name, rows))
            output_rows += len(rows)
        summary = {
            'sheet': sheet, 'splitTarget': target, 'sourceRows': len(records), 'groupCount': len(grouped),
            'outputRows': output_rows, 'outputGroups': len(selected), 'outputFiles': int(bool(selected)) if target == 'sheets' else len(selected),
            'skippedGroups': len(grouped) - len(selected), 'skippedRows': len(records) - output_rows,
        }
        return source, schema, selected, skipped, summary

    def excel_split_by_column_preview(self, options: Dict = None):
        try:
            _, _, selected, skipped, summary = self._split_groups(self._validate_payload(options))
            return {
                'code': 0, 'dryRun': True, 'msg': f'预计导出 {summary["outputGroups"]} 组，跳过 {summary["skippedGroups"]} 组',
                'summary': summary, 'skipped': skipped,
                'groups': [{'label': label, 'rows': len(rows), 'name': name} for label, name, rows in selected[:100]],
            }
        except TaskCancelled:
            raise
        except Exception as exc:
            return {'code': -1, 'msg': f'预览拆分失败：{exc}'}

    def excel_split_by_column(self, options: Dict = None):
        """Export independent workbooks or one workbook containing the selected groups."""
        try:
            opts = self._validate_payload(options)
            source, schema, selected, skipped, summary = self._split_groups(opts)
            if not selected:
                raise ValueError('没有满足条件的分组可导出，请调整最少行数或检查表头')
            directory = self._ensure_output_dir(source, opts.get('outputDir', ''), 'split')
            if summary['splitTarget'] == 'sheets':
                dest = directory / generated_name(self._safe_filename_part(source.stem, '工作簿'), '_按列拆分', '.xlsx')
                files = [str(self._write_sheets(schema, ((name, rows) for _, name, rows in selected), dest))]
            else:
                files = []
                for index, (_, name, rows) in enumerate(selected, 1):
                    report_progress(index - 1, len(selected), f'正在导出分组 {index}/{len(selected)}')
                    files.append(str(self._write_rows(schema, rows, directory / name)))
            return {
                'code': 0, 'msg': f'已导出 {len(selected)} 个分组，共 {len(files)} 份工作簿',
                'groups': [{'label': label, 'rows': len(rows), 'name': name} for label, name, rows in selected],
                'summary': summary, 'skipped': skipped, 'files': files, 'outputDir': str(directory),
            }
        except TaskCancelled:
            raise
        except Exception as exc:
            return {'code': -1, 'msg': f'拆分失败：{exc}'}

    def _compare_workbooks(self, options, *, preview):
        opts = self._validate_payload(options)
        base = self._ensure_excel_file(opts.get('filePath') or opts.get('baseFilePath', ''))
        other = self._ensure_excel_file(opts.get('compareFilePath', ''))
        base_header = header_row_number(opts.get('headerRow'))
        other_header = header_row_number(opts.get('compareHeaderRow'), base_header)

        def read(path, name, header_row, signature):
            schema, rows, title = self._load_sheet(path, name, {**opts, 'headerRow': header_row, 'headerSignature': signature})
            return Sheet(path, title, schema, self._rows_to_dicts(schema, rows, title), header_row)

        base_sheet = read(base, opts.get('sheetName'), base_header, opts.get('headerSignature'))
        other_sheet = read(other, opts.get('compareSheetName'), other_header, opts.get('compareHeaderSignature'))
        destination = None
        if not preview:
            directory = self._ensure_output_dir(base, opts.get('outputDir', ''), 'compare')
            filename = str(opts.get('outputName') or generated_name(f'{base.stem[:60]}_vs_{other.stem[:60]}', '_核对报告', '.xlsx'))
            if not filename.lower().endswith('.xlsx'):
                filename += '.xlsx'
            destination = directory / Path(filename).name
        return compare_sheets(base_sheet, other_sheet, opts, destination)

    def excel_compare_preview(self, options: Dict = None):
        """Compute full-sheet statistics and bounded review samples without creating a file."""
        try:
            return self._compare_workbooks(options, preview=True)
        except TaskCancelled:
            raise
        except Exception as exc:
            return {'code': -1, 'msg': f'核对预览失败：{exc}'}

    def excel_compare(self, options: Dict = None):
        try:
            return self._compare_workbooks(options, preview=False)
        except TaskCancelled:
            raise
        except Exception as exc:
            return {'code': -1, 'msg': f'两表核对失败：{exc}'}

    # -------- internal helpers --------

    def _group_records(self, rows: List[Dict[str, Any]], group_by: str, empty_label='未分组') -> Dict[str, List[Dict[str, Any]]]:
        if not group_by:
            return {}
        typed = defaultdict(list)
        for row in rows:
            checkpoint()
            value = row.get(group_by)
            blank = value is None or (isinstance(value, str) and not value.strip())
            if isinstance(value, float) and value.is_integer():
                value = int(value)
            label = empty_label if blank else value if isinstance(value, str) else self._normalize_cell(value)
            kind = ('空值' if blank else '布尔' if isinstance(value, bool) else
                    '数字' if isinstance(value, (int, float)) else '日期' if isinstance(value, (date, datetime)) else '文本')
            cell_type = row.get('_cells', {}).get(group_by, {}).get('type')
            if cell_type == 'f':
                kind = '公式'
            elif cell_type == 'e':
                kind = '错误值'
            typed[(kind, label)].append(row)
        labels = defaultdict(int)
        for _, label in typed:
            labels[label] += 1
        grouped = {}
        for (kind, label), group in typed.items():
            display = f'{label}（{kind}）' if labels[label] > 1 else label
            unique, index = display, 2
            while unique in grouped:
                unique, index = f'{display}_{index}', index + 1
            grouped[unique] = group
        return grouped

    @staticmethod
    def _table_options(options, table):
        # Clearing an override re-enables the current default. The main sheet's
        # header fingerprint never belongs to a separately selected workbook.
        shared = options or {}
        default_row = header_row_number(shared.get('headerRow'))
        return {**shared, **table,
                'headerRow': header_row_number(table.get('headerRow'), default_row),
                'headerSignature': table.get('headerSignature')}

    def _load_union_tables(self, tables, options):
        """Append by the first occurrence of each column name. Missing cells stay empty."""
        schema, seen, records = [], set(), []
        for table in tables:
            path = self._ensure_excel_file(table.get('path', ''))
            header, rows, sheet = self._load_sheet(path, table.get('sheet'), self._table_options(options, table))
            for column in header:
                if column not in seen:
                    schema.append(column)
                    seen.add(column)
            if len(schema) > 16384:
                raise ValueError('合并后列数超过 Excel 工作表限制，请改用首表字段映射')
            if header != schema[:len(header)] and any(cell.get('type') == 'f' for row in rows for cell in row):
                raise ValueError(f'{path.name} 的字段位置与合并结果不同，保留公式可能引用错误列，请选择缓存值策略')
            records.extend(self._rows_to_dicts(header, rows, sheet))
        return schema, records

    def _load_merge_tables(self, schema: Sequence[str], tables: List[Dict[str, Any]], options=None) -> List[Dict[str, Any]]:
        merged: List[Dict[str, Any]] = []
        for table in tables:
            table_path = self._ensure_excel_file(table.get('path', ''))
            sheet_name = table.get('sheet')
            settings = self._table_options(options, table)
            header, rows, sheet = self._load_sheet(table_path, sheet_name, settings)
            mapping = table.get('fieldMapping') or (options or {}).get('fieldMapping') or {}
            if not isinstance(mapping, dict):
                raise ValueError(f'{table_path.name} 的字段映射格式错误')
            pairs = [(column, mapping.get(column, column)) for column in schema]
            available = set(header)
            for _, source_column in pairs:
                if source_column not in available:
                    raise ValueError(f'{table_path.name} 缺少字段 {source_column}，请配置字段映射')
            reordered = [source_column for _, source_column in pairs] != header
            for row in self._rows_to_dicts(header, rows, sheet):
                checkpoint()
                mapped = {'_source': sheet, '_cells': {}}
                for column, source_column in pairs:
                    mapped[column] = row.get(source_column)
                    mapped['_cells'][column] = row['_cells'].get(source_column, {})
                if reordered and any(cell.get('type') == 'f' for cell in mapped['_cells'].values()):
                    raise ValueError(f'{table_path.name} 的字段位置或数量改变，保留公式可能引用错误列，请选择缓存值策略')
                merged.append(mapped)
        return merged
