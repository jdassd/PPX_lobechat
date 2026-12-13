"""Check editor and workflow inputs without touching the file system."""
from __future__ import annotations

import math
import re

from api.core.excel_options import comparison_columns, comparison_issue, header_row_number
from api.core.workflow_bindings import BINDING, DeferredBinding


_ALIASES = {
    'excel_compare': {'filePath': 'baseFilePath'},
    'excel_split_by_column': {'column': 'groupBy'},
    'word_batch_replace': {'rules': 'searchText'},
    'ocr_pdf': {'filePath': 'file'},
    'ocr_image': {'filePath': 'file'},
    'ocr_table': {'filePath': 'file'},
    'image_crop': {'file': 'files'},
    **{operation: {'files': 'fileList'} for operation in
       ('format_center_convert', 'format_center_images_to_pdf', 'format_center_merge_pdfs', 'video_concat')},
}
_MERGES = {'format_center_merge_pdfs', 'pdf_merge', 'word_merge', 'video_concat', 'image_concat'}
_FILTERS = {'file_search', 'file_batch_copy', 'file_batch_delete', 'file_batch_rename', 'file_auto_classify', 'file_deduplicate'}


def _empty(value):
    return value is None or value == '' or value == []


def canonical_arguments(method, source):
    """Read historic aliases only when the operation would use them."""
    args = dict(source)
    for key, alias in _ALIASES.get(method, {}).items():
        if not _empty(args.get(key)) or _empty(args.get(alias)):
            continue
        value = args[alias]
        if method == 'word_batch_replace':
            value = [{'search': value, 'replace': args.get('replaceText', '')}]
        elif method == 'image_crop':
            if not isinstance(value, list) or len(value) != 1:
                continue
            value = value[0]
        args[key] = value
    if method.startswith('format_center_') and isinstance(args.get('files'), str) and not BINDING.search(args['files']):
        args['files'] = [args['files']]
    if method == 'document_index_build':
        for key in ('files', 'directories'):
            if isinstance(args.get(key), str) and args[key] and not BINDING.search(args[key]):
                args[key] = [args[key]]
    return args


def _check_pages(value):
    from api.core.pdf_pages import page_intervals
    if value is None:
        return ''
    if not isinstance(value, str):
        return '页码范围应为文字，例如 1-3,5'
    if value.strip():
        try:
            page_intervals(value)
        except ValueError as exc:
            return str(exc)
    return ''


def _path(value):
    if isinstance(value, dict):
        value = value.get('path')
    return isinstance(value, str) and bool(value.strip()) and '\x00' not in value


def _field_error(info, value, binding):
    label = info['label']
    kind = info['type']
    if kind in {'number', 'datetime'}:
        if info.get('allowNumericString') and isinstance(value, str):
            try:
                value = float(value)
            except (ValueError, OverflowError):
                return label + '必须是数字'
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return label + '必须是数字'
        if isinstance(value, float) and not math.isfinite(value):
            return label + '必须是有限数字'
        if kind == 'datetime' and value < 0:
            return label + '必须是有效时间'
        if info.get('integer') and not isinstance(value, int) and not (info.get('allowNumericString') and value.is_integer()):
            return label + '必须是整数'
        if info.get('min') is not None and value < info['min']:
            return f'{label}不能小于 {info["min"]}'
        if info.get('max') is not None and value > info['max']:
            return f'{label}不能大于 {info["max"]}'
    elif kind == 'boolean' and not isinstance(value, bool):
        return label + '必须为开关值'
    elif kind == 'textarea' and not info.get('acceptStructured') and not isinstance(value, str):
        return label + '必须是文本'
    elif kind in {'files', 'list', 'paths', 'directories', 'tables'}:
        if not isinstance(value, list):
            return label + '必须为列表'
        if kind != 'list':
            for number, entry in enumerate(value, 1):
                if binding(entry):
                    continue
                if (kind == 'tables' and not isinstance(entry, dict)) or not _path(entry):
                    return f'{label}第 {number} 项缺少可用路径'
                if kind == 'tables' and not binding(entry.get('headerRow')):
                    try:
                        header_row_number(entry.get('headerRow'))
                    except ValueError as exc:
                        return f'{label}第 {number} 项：{exc}'
                if info.get('pageRanges') and isinstance(entry, dict) and not binding(entry.get('pageSpec')):
                    issue = _check_pages(entry.get('pageSpec'))
                    if issue:
                        return f'{label}第 {number} 项：{issue}'
    elif kind in {'file', 'directory'} and not _path(value):
        return label + '必须是路径'
    elif kind == 'json':
        if not isinstance(value, (dict, list)):
            return label + '必须是对象或列表'
        if info.get('jsonType') == 'array' and not isinstance(value, list):
            return label + '必须是 JSON 列表'
    elif kind in {'object', 'mapping', 'mapping-number'}:
        if not isinstance(value, dict):
            return label + '必须是映射对象'
        for child in info.get('fields') or []:
            item = value.get(child['name'])
            if not _empty(item) and not binding(item):
                issue = _field_error(child, item, binding)
                if issue:
                    return issue
    elif kind == 'select' and info.get('options'):
        choices = [item['value'] if isinstance(item, dict) else item for item in info['options']]
        if not any(choice == value and isinstance(choice, bool) == isinstance(value, bool) for choice in choices):
            return label + '不在支持的选项中'
    return ''


def _validation_value(method, info, value):
    """Allow older saved inputs already normalized by the operation itself."""
    key = info['name']
    if method == 'video_format_convert' and key == 'qualityPreset' and value in ('origin', 'original', 'source'):
        return info, 'copy'
    if method in _FILTERS and key == 'extensions' and isinstance(value, str):
        return info, [item for item in re.split(r'[,，;；\s]+', value) if item]
    if method == 'document_index_build' and isinstance(value, str):
        if key in {'files', 'directories'}:
            return info, [value]
        if key == 'extensions':
            return info, [item.strip() for item in value.split(',') if item.strip()]
    if method == 'excel_compare' and key in {'keyColumns', 'compareColumns'} and isinstance(value, str):
        return info, [item.strip() for item in re.split(r'[,，|]', value) if item.strip()]
    if method in {'ocr_image', 'ocr_pdf', 'ocr_table'}:
        if key in {'rotation', 'dpi', 'columnTolerance', 'confidenceThreshold'}:
            # The UI gives recommended bounds. Older documents use numeric
            # strings, signed rotation and values clamped by the OCR service.
            return {**info, 'allowNumericString': True, 'min': None, 'max': None,
                    'integer': key == 'rotation'}, value
    return info, value


def _office_checks(method, args, known, binding, error):
    if method == 'word_cut' and (args.get('mode') or 'range') == 'range' and known('startPage', 'endPage'):
        try:
            start = int(args.get('startPage') or 1)
            if not _empty(args.get('endPage')) and int(args['endPage']) < start:
                error('endPage', '结束页不能在起始页之前')
        except (ValueError, TypeError, OverflowError):
            pass  # The numeric field already reports an invalid number.
    if method == 'word_batch_replace':
        scopes = ('includeBody', 'includeTables', 'includeHeadersFooters')
        if known(*scopes) and not any(args.get(key, True) for key in scopes):
            error('includeBody', '请至少选择一个替换范围')
        rules = args.get('rules')
        if isinstance(rules, list) and rules:
            has_search = False
            for index, row in enumerate(rules, 1):
                if binding(row):
                    has_search = True
                    continue
                if not isinstance(row, dict):
                    error('rules', f'第 {index} 条替换规则格式错误')
                    break
                # As in compile_rules(), spaces are literal search characters.
                # An entirely empty editor row is harmless beside a real rule.
                if row.get('search'):
                    has_search = True
                elif row.get('replace') not in (None, '') and not binding(row.get('replace')):
                    error('rules', f'第 {index} 条规则缺少查找内容')
                    break
            else:
                if not has_search:
                    error('rules', '请至少填写一条有效的查找内容')
    if method == 'excel_compare' and known('compareMode'):
        def columns(key):
            raw = args.get(key)
            if not known(key) or (isinstance(raw, list) and any(binding(item) for item in raw)):
                return None
            try:
                return comparison_columns(raw)
            except ValueError as exc:
                if isinstance(raw, list):  # The field check already rejects other types.
                    error(key, str(exc))
                return None

        issue = comparison_issue(args.get('compareMode', 'legacy'), columns('keyColumns'), columns('compareColumns'))
        if issue:
            error(*issue)
    if method == 'excel_merge_tables' and args.get('schemaMode') == 'union':
        for key in ('schemaText', 'fieldMapping'):
            if known(key) and args.get(key):
                error(key, '按全部列名合并时，请清空自定义表头和列映射')
        tables = args.get('tables')
        if isinstance(tables, list) and any(isinstance(row, dict) and row.get('fieldMapping')
                                             and not binding(row['fieldMapping']) for row in tables):
            error('tables', '按全部列名合并时，请清空每张工作表的列映射')
    if method in {'excel_process', 'excel_merge_tables'}:
        first, levels = args.get('sortBy'), args.get('sortLevels')
        if not isinstance(levels, list) or not levels:
            return
        if known('sortBy') and (not isinstance(first, str) or not first.strip()):
            error('sortBy', '请先设置首个排序字段，再添加次级排序')
        used = {first} if isinstance(first, str) and known('sortBy') else set()
        for index, row in enumerate(levels, 2):
            if binding(row):
                continue
            column = row.get('field') if isinstance(row, dict) else None
            if not isinstance(column, str) or not column.strip():
                error('sortLevels', f'第 {index} 级排序缺少字段名')
                break
            if not binding(column):
                if column in used:
                    error('sortLevels', f'第 {index} 级排序使用了重复的字段')
                    break
                used.add(column)
            order = row.get('order', 'asc')
            if not binding(order) and order not in ('asc', 'desc'):
                error('sortLevels', f'第 {index} 级排序方向应为升序或降序')
                break


def validate_contract(descriptor, args, *, allow_bindings, detailed, deferred_fields):
    errors = []

    def error(field, message):
        errors.append({'field': field, 'message': message} if detailed else message)

    if descriptor is None:
        error('', '未知操作')
        return errors
    if not isinstance(args, dict):
        error('', '参数必须为对象')
        return errors

    def binding(value):
        return isinstance(value, DeferredBinding) or (
            allow_bindings and isinstance(value, str) and bool(BINDING.search(value)))

    def known(*fields):
        return all(key not in deferred_fields and not binding(args.get(key)) for key in fields)

    method = descriptor.id
    args = canonical_arguments(method, args)
    for info in descriptor.fields:
        key = info['name']
        if info.get('ignoreCase') and known(key) and isinstance(args.get(key), str):
            args[key] = args[key].lower()
        if info.get('timecode') and known(key) and key in args:
            from api.core.video_media import seconds
            try:
                args[key] = seconds(args[key], info['label'])
            except (ValueError, OverflowError) as exc:
                error(key, str(exc) if isinstance(exc, ValueError) else info['label'] + '超出支持范围')
                args[key] = None
    defaults = {info['name']: info.get('default') for info in descriptor.fields}
    for info in descriptor.fields:
        key = info['name']
        if not known(key):
            continue
        if any(not known(parent) or args.get(parent, defaults.get(parent)) not in (
                expected if isinstance(expected, list) else [expected])
               for parent, expected in (info.get('when') or {}).items()):
            continue
        value = args.get(key)
        if _empty(value):
            alias = _ALIASES.get(method, {}).get(key)
            if info.get('required') and not (alias and (args.get(alias) or not known(alias))):
                error(key, info['label'] + '不能为空')
            continue
        validation_info, value = _validation_value(method, info, value)
        issue = _field_error(validation_info, value, binding)
        if issue:
            error(key, issue)

    page_key = {'format_center_convert': 'pdfPageSpec', 'pdf_to_word': 'pageSpec'}.get(method)
    if page_key and known(page_key):
        issue = _check_pages(args.get(page_key))
        if issue:
            error(page_key, issue)
    if method.startswith(('word_', 'excel_')):
        _office_checks(method, args, known, binding, error)
    if method in {'video_cut', 'video_extract_audio'} and known('start', 'end'):
        # Zero is the historic sentinel for "through the end".
        if args.get('end') and args['end'] <= (args.get('start') or 0):
            error('end', '结束时间必须大于开始时间')
    if method == 'video_compress':
        if known('maxHeight') and args.get('maxHeight') == 1:
            error('maxHeight', '最大高度请填 0 或至少 2 像素')
        target = args.get('targetSizeMB')
        if args.get('mode') == 'size' and known('targetSizeMB') and (
                _empty(target) or (isinstance(target, (int, float)) and target <= 0)):
            error('targetSizeMB', '目标体积必须大于 0 MB')
    if method == 'format_center_convert' and known('targetFormat', 'targets'):
        if not args.get('targetFormat') and not args.get('targets'):
            error('targetFormat', '请指定统一目标格式，或为每个文件设置目标格式')
    if method in _MERGES and known('files', 'fileList'):
        files = args.get('files') or args.get('fileList')
        if isinstance(files, list) and len(files) == 1:
            error('files', '合并至少需要两个输入文件')
    if method == 'file_compress':
        if args.get('baseDir') and known('baseDir', 'outputDir') and not args.get('outputDir'):
            error('outputDir', '保留相对路径时请明确选择输出目录')
        name = args.get('archiveName')
        if isinstance(name, str) and known('archiveName') and (name in {'.', '..'} or any(char in name for char in '/\\:')):
            error('archiveName', '压缩包名称只能是文件名，不能包含目录')
    if method in _FILTERS:
        if known('keyword'):
            keyword = args.get('keyword')
            if args.get('requireKeyword') is True and (not isinstance(keyword, str) or not keyword.strip()):
                error('keyword', '此任务原来按关键词筛选，请填写关键词，避免处理整个目录')
            elif keyword is not None and not isinstance(keyword, str):
                error('keyword', '文件名关键词必须是文本')
        extensions = args.get('extensions')
        if isinstance(extensions, list) and any(not binding(ext) and (
                not isinstance(ext, str) or not ext.strip().removeprefix('*.').lstrip('.')) for ext in extensions):
            error('extensions', '扩展名列表中存在无效值，请逐行填写扩展名')
        for start, end, message in (('minSize', 'maxSize', '最小大小不能大于最大大小'),
                                    ('modifiedStart', 'modifiedEnd', '开始时间不能晚于结束时间')):
            low, high = args.get(start), args.get(end)
            if (known(start, end) and isinstance(low, (int, float)) and isinstance(high, (int, float))
                    and high > 0 and low > high):
                error(end, message)
    if method in {'file_auto_classify', 'file_batch_copy'} and known('directory', 'sourceDir'):
        if not args.get('directory') and not args.get('sourceDir'):
            error('directory' if method == 'file_auto_classify' else 'sourceDir', '请选择来源目录')
    if method == 'document_index_build' and known('directories', 'files') and not (args.get('directories') or args.get('files')):
        error('files', '请至少选择一个文件或索引目录')
    if method == 'image_batch_compress' and args.get('mode') == 'size':
        if known('targetSizeKB') and _empty(args.get('targetSizeKB')):
            error('targetSizeKB', '请填写目标大小（KB）')
        low, quality = args.get('minQuality'), args.get('quality', 80)
        if known('minQuality', 'quality') and isinstance(low, (int, float)) and isinstance(quality, (int, float)) and low > quality:
            error('minQuality', '最低质量不能高于压缩质量')
    if method == 'image_crop' and known('outputWidth', 'outputHeight'):
        if _empty(args.get('outputWidth')) != _empty(args.get('outputHeight')):
            error('outputWidth', '输出宽度和高度必须同时提供')
    if method == 'image_add_watermark' and known('watermarkType'):
        if args.get('watermarkType') == 'image':
            if known('watermarkImage') and not args.get('watermarkImage'):
                error('watermarkImage', '请选择水印图片')
        elif known('text') and not str(args.get('text') or '').strip():
            error('text', '请输入文字水印内容')
    return errors
