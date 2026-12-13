"""Bounded, path-level provenance plus metadata checks, without reading file contents."""
from __future__ import annotations

import ntpath
import os
import re
import stat

from api.core.operation_validation import canonical_arguments
from api.operations import OPERATIONS

MAX_ORIGINS = 200


def path_identity(value):
    if not isinstance(value, str) or not value or len(value) > 4096 or any(c in value for c in '\x00\n\r'):
        return None
    if re.match(r'^[a-zA-Z]:[\\/]', value) or value.startswith(('\\\\', '//')):
        return ntpath.normcase(ntpath.normpath(value))
    if '://' in value:
        return None
    return os.path.normcase(os.path.abspath(os.path.expanduser(value)))


def primary_paths(method, args):
    descriptor = OPERATIONS.get(method)
    if not descriptor or not args or not isinstance(args[0], dict):
        return set()

    # Count traversal nodes separately from files. One 10,000-file list
    # already uses 10,001 nodes, and a table may nest each path in an object.
    budget = [100000]

    def values(value, parts, depth=0):
        budget[0] -= 1
        if depth > 12 or budget[0] < 0:
            return
        if isinstance(value, list):
            for item in value[:10000]:
                yield from values(item, parts, depth + 1)
        elif parts and isinstance(value, dict):
            yield from values(value.get(parts[0]), parts[1:], depth + 1)
        elif not parts:
            identity = path_identity(value.get('path') if isinstance(value, dict) else value)
            if identity:
                yield identity

    source = canonical_arguments(method, args[0])
    paths = {path for field in descriptor.primaryInputFields for path in values(source, field.split('.'))}
    if isinstance(args[0].get('_retryInputs'), list):
        paths &= {path_identity(item) for item in args[0]['_retryInputs']}
    return paths


def validate_origins(raw, method, args, source_lookup):
    if raw is None:
        return [], []
    if not isinstance(raw, list):
        return [], ['来源信息必须为数组，已忽略']
    warnings = []
    if len(raw) > MAX_ORIGINS:
        warnings.append('来源信息超过 200 项，超出部分已忽略')
    paths = primary_paths(method, args)
    accepted, seen = [], set()
    # One lookup per source. Keep only identifiers relevant to this submission,
    # not whole history snapshots or every output of a large source batch.
    requested = {path_identity(item.get('inputPath')) for item in raw[:MAX_ORIGINS] if isinstance(item, dict)}
    sources = {}

    def warn(message):
        if message not in warnings:
            warnings.append(message)

    for item in raw[:MAX_ORIGINS]:
        if not isinstance(item, dict):
            warn('来源信息格式无效，已忽略')
            continue
        input_path, asset_path, source_id = item.get('inputPath'), item.get('sourceAssetPath'), item.get('sourceTaskId')
        identity = path_identity(input_path)
        if not identity or not isinstance(source_id, str) or not source_id or len(source_id) > 128:
            warn('来源信息格式无效，已忽略')
            continue
        if identity not in paths:
            warn('来源文件不在本次主输入中，已忽略')
            continue
        if identity != path_identity(asset_path):
            warn('来源输出路径与输入不一致，已忽略')
            continue
        if source_id not in sources:
            source = source_lookup(source_id)
            known = set()
            if source:
                for asset in source.get('outputs') or []:
                    if isinstance(asset, dict) and asset.get('kind') == 'file':
                        candidate = path_identity(asset.get('path'))
                        if candidate in requested:
                            known.add(candidate)
                sources[source_id] = (source.get('method'), source.get('createdAt'), known)
            else:
                sources[source_id] = None
        if sources[source_id] is None:
            warn('来源任务已清理或不存在，已忽略')
            continue
        source_method, created, recorded = sources[source_id]
        if identity not in recorded:
            warn('来源任务未记录该输出文件，已忽略')
            continue
        key = (identity, source_id)
        if key in seen:
            continue
        seen.add(key)
        accepted.append({'inputPath': input_path, 'sourceTaskId': source_id, 'sourceAssetPath': asset_path,
                         'sourceMethod': source_method, 'sourceCreatedAt': created,
                         'validation': 'primary-path-output-v1'})
    return accepted, warnings


def origin_versions(origins, source_lookup):
    """Hold the version from each producing task until dispatch, even if history is cleared."""
    requested = {}
    for origin in origins:
        source_id = origin.get('sourceTaskId')
        key = path_identity(origin.get('inputPath'))
        if key and isinstance(source_id, str):
            requested.setdefault(source_id, set()).add(key)
    versions = {}
    for source_id, keys in requested.items():
        source = source_lookup(source_id)
        if not source:
            continue
        for asset in source.get('outputs') or []:
            key = path_identity(asset.get('path'))
            if key in keys and asset.get('kind') == 'file' and asset.get('modified') is not None:
                versions[(source_id, key)] = (asset.get('size'), str(asset['modified']))
    return versions


def inspect_output(path, recorded):
    """Check only an absolute recorded path. Never perform I/O under the task lock."""
    if not recorded or not path_identity(path) or not os.path.isabs(path):
        return {'path': path, 'unverified': True}
    item = {'path': path, 'exists': False}
    try:
        info = os.stat(path)
        if stat.S_ISREG(info.st_mode):
            current = (info.st_size, str(info.st_mtime_ns))
            item.update(exists=True, size=current[0], modified=current[1])
            if recorded[1] is None:
                item['unverified'] = True
            elif recorded != current:
                item['replaced'] = True
        else:
            item['reason'] = '原位置已不是普通文件'
    except (FileNotFoundError, NotADirectoryError):
        item['reason'] = '文件已移动或删除'
    except (OSError, ValueError):
        item['reason'] = '文件暂时无法访问'
    return item


def current_origins(origins, versions):
    from api.core.context import checkpoint

    kept = []
    for origin in origins:
        checkpoint()
        path = origin.get('inputPath')
        source_id = origin.get('sourceTaskId')
        version = versions.get((source_id, path_identity(path))) if isinstance(source_id, str) else None
        # Legacy tasks can only prove the path association. Do not invent
        # an original timestamp by querying the file at retry time.
        if version:
            check = inspect_output(path, version)
            if not check.get('exists') or check.get('replaced') or check.get('unverified'):
                continue
        kept.append(origin)
    return kept


def retry_origins(origins, method, args):
    paths = primary_paths(method, args)
    return [dict(item) for item in origins[:MAX_ORIGINS]
            if isinstance(item, dict) and item.get('validation') == 'primary-path-output-v1'
            and path_identity(item.get('inputPath')) in paths]
