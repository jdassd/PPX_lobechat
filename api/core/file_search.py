"""One bounded, cancellable filename-search contract on every platform."""
from __future__ import annotations

import fnmatch
import math
import os
import re
import stat
import time
from pathlib import Path

from api.core.context import checkpoint
from api.utils import format_bytes

_INTERNAL_DIRECTORIES = {'.ppx_recycle', '.ppx_history'}
_WORKSPACE = re.compile(r'\.ppx-(?:job|extract|convert)-[a-z0-9_]{8}', re.I)
_TEMPORARY = re.compile(r'\..+\.[0-9a-f]{32}\.tmp(?:\..*)?', re.I)


class _SearchStopped(Exception):
    pass


def is_link(metadata):
    """Include Windows junctions, which need not be reported as symlinks."""
    return stat.S_ISLNK(metadata.st_mode) or bool(
        getattr(metadata, 'st_file_attributes', 0) & getattr(stat, 'FILE_ATTRIBUTE_REPARSE_POINT', 0x400)
    )


def internal_directory(name):
    """Keep concurrent PPX jobs' private workspaces out of user batches."""
    return name.casefold() in _INTERNAL_DIRECTORIES or bool(_WORKSPACE.fullmatch(name))


def temporary_file(name):
    return bool(_TEMPORARY.fullmatch(name))


def check_user_directory(path):
    """Check both spellings so a chosen alias cannot expose PPX recovery data."""
    for directory in (path.absolute(), path.resolve()):
        if any(internal_directory(part) for part in directory.parts):
            raise ValueError(f'请在回收、历史和任务临时目录之外选择文件夹：{path}')


def normalize_extensions(values):
    if isinstance(values, str):
        values = re.split(r'[,，;；\s]+', values)
    if not isinstance(values, (list, tuple, set)):
        raise ValueError('扩展名应为列表或用逗号分隔的文字')
    extensions = [str(ext).strip().removeprefix('*.').lstrip('.').casefold() for ext in values if ext]
    return [ext for ext in extensions if ext]


def parse_file_filters(options):
    keyword = options.get('keyword')
    if options.get('requireKeyword') is True and (not isinstance(keyword, str) or not keyword.strip()):
        raise ValueError('此任务原来按关键词筛选，请填写关键词，避免处理整个目录')
    filters = {
        'keyword': str(options.get('keyword') or ''),
        'match_mode': options.get('matchMode') or 'contains',
        'match_path': bool(options.get('matchPath')),
        'case_sensitive': bool(options.get('caseSensitive')),
        'extensions': normalize_extensions(options.get('extensions') or []),
        'min_size': int(options.get('minSize') or 0),
        'max_size': int(options.get('maxSize') or 0),
        'start_time': float(options.get('modifiedStart') or 0),
        'end_time': float(options.get('modifiedEnd') or 0),
        'recursive': bool(options.get('recursive', True)),
        'retry_inputs': options.get('_retryInputs'),
    }
    if filters['match_mode'] not in {'contains', 'exact', 'wildcard'}:
        raise ValueError('请选择包含、完全匹配或通配符')
    for name in ('min_size', 'max_size', 'start_time', 'end_time'):
        if not math.isfinite(filters[name]) or filters[name] < 0:
            raise ValueError('大小和修改时间必须是非负有限数值')
    if filters['max_size'] and filters['min_size'] > filters['max_size']:
        raise ValueError('最小大小不能大于最大大小')
    if filters['end_time'] and filters['start_time'] > filters['end_time']:
        raise ValueError('修改时间的开始值不能晚于结束值')
    return filters


def file_matcher(filters):
    """Build the same literal, exact or wildcard predicate before any result limit."""
    match_path = filters.get('match_path')
    case_sensitive = filters.get('case_sensitive')
    mode = filters.get('match_mode', 'contains')
    keyword = filters.get('keyword', '')
    if match_path:
        keyword = keyword.replace('\\', '/')
    if not case_sensitive:
        keyword = keyword.casefold()
    # Only * and ? have special meaning. [1] is a common literal in downloads.
    wildcard = re.compile(fnmatch.translate(keyword.replace('[', '[[]'))) if mode == 'wildcard' and keyword else None
    extensions = {value.casefold() for value in filters.get('extensions', [])}

    def matches(path, metadata):
        if extensions and path.suffix.lstrip('.').casefold() not in extensions:
            return False
        if keyword:
            subject = path.as_posix() if match_path else path.name
            if not case_sensitive:
                subject = subject.casefold()
            if wildcard:
                if not wildcard.fullmatch(subject):
                    return False
            elif mode == 'exact':
                if subject != keyword:
                    return False
            elif keyword not in subject:
                return False
        if filters.get('min_size') and metadata.st_size < filters['min_size']:
            return False
        if filters.get('max_size') and metadata.st_size > filters['max_size']:
            return False
        if filters.get('start_time') and metadata.st_mtime < filters['start_time']:
            return False
        if filters.get('end_time') and metadata.st_mtime > filters['end_time']:
            return False
        return True

    return matches


def search_files(directory, filters, limit, *, max_entries=500000, max_depth=128, max_seconds=30):
    """Search only regular files inside the chosen root; never follow links.

    Results are complete only after traversal finishes. Finding one additional
    eligible file proves truncation; filtered-out files never consume the limit.
    Scan problems retain usable matches but explicitly make the result partial.
    """
    check_user_directory(Path(directory))
    root = Path(directory).resolve()
    result = {'items': [], 'truncated': False, 'complete': True, 'scannedEntries': 0,
              'skippedLinks': 0, 'skippedInternal': 0, 'errorCount': 0, 'errors': [], 'limit': limit}
    started = time.monotonic()
    matches = file_matcher(filters)

    def issue(path, code, message):
        result['errorCount'] += 1
        result['complete'] = False
        if len(result['errors']) < 20:
            result['errors'].append({'path': str(path), 'code': code, 'message': message})

    def budget(path):
        checkpoint()
        if result['scannedEntries'] >= max_entries:
            issue(path, 'SEARCH_SCAN_LIMIT', f'已检查 {max_entries} 个条目，请缩小搜索目录')
            raise _SearchStopped
        if time.monotonic() - started >= max_seconds:
            issue(path, 'SEARCH_TIME_LIMIT', '搜索达到时间上限，请缩小范围后重试')
            raise _SearchStopped

    def visit(folder, depth):
        budget(folder)
        if depth > max_depth:
            issue(folder, 'SEARCH_DEPTH_LIMIT', f'子目录层级超过 {max_depth} 层')
            return
        try:
            with os.scandir(folder) as entries:
                for entry in entries:
                    budget(folder)
                    result['scannedEntries'] += 1
                    if internal_directory(entry.name) or temporary_file(entry.name):
                        result['skippedInternal'] += 1
                        continue
                    path = Path(entry.path)
                    excluded = filters.get('exclude_directory')
                    if excluded is not None and (path == excluded or excluded in path.parents):
                        continue
                    try:
                        metadata = entry.stat(follow_symlinks=False)
                        if is_link(metadata):
                            result['skippedLinks'] += 1
                            continue
                        if stat.S_ISDIR(metadata.st_mode):
                            if filters.get('recursive', True):
                                visit(path, depth + 1)
                            continue
                        if not stat.S_ISREG(metadata.st_mode) or not matches(path, metadata):
                            continue
                        if len(result['items']) == limit:
                            result.update(truncated=True, complete=False)
                            raise _SearchStopped
                        result['items'].append({'name': entry.name, 'path': str(path), 'relativePath': path.relative_to(root).as_posix(),
                                                'size': metadata.st_size, 'sizeText': format_bytes(metadata.st_size),
                                                'modified': metadata.st_mtime, 'ext': path.suffix.lower()})
                    except OSError as exc:
                        issue(path, 'SEARCH_IO', str(exc))
        except OSError as exc:
            issue(folder, 'SEARCH_IO', str(exc))

    try:
        visit(root, 0)
    except _SearchStopped:
        pass
    result['items'].sort(key=lambda item: (item['path'].casefold(), item['path']))
    result['matchedCount'] = len(result['items'])
    result['partial'] = not result['complete']
    return result
