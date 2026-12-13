"""Keep file order, page choices and per-file formats stable across conversion retries."""
from __future__ import annotations

import os
import re
from pathlib import Path

FORMAT_PATTERN = re.compile(r'^[a-z0-9]+$')


def format_token(value):
    """Compare saved formats using the same spelling the converter receives."""
    return str(value or '').strip().lower().lstrip('.')


def _page_choices(item):
    if not isinstance(item, dict):
        return {}
    return {key: item[key] for key in ('pageSpec', 'sourceSignature', 'password') if key in item}


def _entries(options):
    raw_files = options.get('files') or options.get('fileList') or []
    if isinstance(raw_files, (str, os.PathLike)):
        raw_files = [raw_files]
    if not isinstance(raw_files, list):
        raise ValueError('文件列表格式错误')
    if len(raw_files) > 10000:
        raise ValueError('单次最多处理 10000 个文件，请分批转换')
    seen = {}
    pinned = options.get('_resolvedFilesOnly') is True
    for position, item in enumerate(raw_files, 1):
        raw = item.get('path') if isinstance(item, dict) else item
        if not isinstance(raw, (str, os.PathLike)) or not str(raw).strip():
            raise ValueError(f'第 {position} 个输入缺少有效文件路径')
        path = Path(raw).expanduser().resolve()
        identity = os.path.normcase(str(path))
        if pinned and identity != os.path.normcase(os.fspath(raw)):
            raise ValueError(f'第 {position} 个输入的实际路径已变化，请在转换中心重新选择')
        # A link and its target can have different page ranges or formats.
        # Only de-duplicate a repeated selection, never merge two requests.
        selected = os.path.normcase(os.path.abspath(os.path.expanduser(os.fspath(raw))))
        if identity in seen:
            previous, name, first = seen[identity]
            if name != selected or _page_choices(first) != _page_choices(item):
                raise ValueError(f'第 {previous} 和第 {position} 个输入指向同一文件，路径或选页设置不同，请移除重复项后再转换')
            continue
        seen[identity] = (position, selected, item)
        yield item, path, identity


def input_files(options, minimum=1, check_exists=True, *, page_choices=None):
    paths = []
    for item, path, identity in _entries(options):
        if check_exists and not path.is_file():
            raise FileNotFoundError(f'源文件不存在：{path}')
        if page_choices is not None and isinstance(item, dict):
            page_choices[identity] = _page_choices(item)
        paths.append(path)
    if len(paths) < minimum:
        raise ValueError(f'请至少选择 {minimum} 个文件')
    return paths


def conversion_targets(targets, *, pinned=False):
    """Use the same identities for selected targets as for resolved input paths."""
    by_path, by_extension = {}, {}
    if not isinstance(targets, dict):
        raise ValueError('目标格式映射必须是对象')
    for key, target in targets.items():
        key = str(key)
        extension = format_token(key)
        if FORMAT_PATTERN.fullmatch(extension):
            group, identity = by_extension, extension
        elif key:
            actual = key if pinned else str(Path(key).expanduser().resolve())
            group, identity = by_path, os.path.normcase(actual)
        else:
            continue
        if identity in group and format_token(group[identity]) != format_token(target):
            raise ValueError('同一输入文件或源格式指定了不同的转换目标，请检查重复路径、目录链接和扩展名')
        group[identity] = target
    return by_path, by_extension


def pin_conversion_retry(args, manifest, rows):
    """Validate the full original selection before removing any completed files."""
    entries = list(_entries(args))
    recorded = [row.get('input') or row.get('path') for row in rows]
    expected = manifest or recorded
    order = [identity for _, _, identity in entries]
    if (not isinstance(expected, list) or not all(isinstance(key, str) and key for key in expected)
            or order != [os.path.normcase(key) for key in expected]):
        raise ValueError('转换输入的实际路径或顺序与原清单不同，请核对目录链接并重新选择剩余文件')
    results = {os.path.normcase(name): row for name, row in zip(recorded, rows, strict=False) if isinstance(name, str)}
    if len(results) != len(rows) or not results.keys() <= set(order):
        raise ValueError('旧转换记录中的文件与输入清单无法一一对应，请核对已生成的文件')

    by_path, by_ext = conversion_targets(args.get('targets') or {}, pinned=args.get('_resolvedFilesOnly') is True)
    paths, originals = [], []
    targets = dict(by_ext)
    for item, path, identity in entries:
        name = str(path)
        paths.append(name)
        originals.append({**item, 'path': name} if isinstance(item, dict) else name)
        if identity in by_path:
            targets[name] = by_path[identity]
        selected = by_path.get(identity, by_ext.get(path.suffix.lower().lstrip('.'), args.get('targetFormat')))
        prior = results.get(identity, {}).get('targetFormat')
        if prior and format_token(prior) != format_token(selected):
            raise ValueError('原记录中的转换目标与当前文件不匹配，请在转换中心核对逐文件目标')
    if args.get('targets'):
        args['targets'] = targets
    args['_resolvedFilesOnly'] = True
    return originals, paths
