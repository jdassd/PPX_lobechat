"""Validate and plan portable member names before writing an archive or extraction."""
from __future__ import annotations

import os
import stat
from pathlib import Path, PurePosixPath

from api.core.context import checkpoint
from api.core.file_rename import validate_leaf
from api.core.file_search import check_user_directory, internal_directory, is_link, temporary_file


class ArchiveNames:
    def __init__(self):
        self.seen = {}
        self.folders = set()
        self.parents = set()
        self.files = set()

    def claim(self, name, is_directory, identity):
        checkpoint()
        relative = PurePosixPath(name)
        parts = relative.parts
        if not parts or relative.is_absolute() or '..' in parts or '\\' in name or '\x00' in name:
            raise ValueError(f'归档包含不安全路径：{name}')
        for part in parts:
            validate_leaf(part)
            if internal_directory(part):
                raise ValueError(f'不能归档或写入 PPX 回收、历史或任务临时目录：{name}')
        name = relative.as_posix()
        key = name.casefold()
        parents = {parent.as_posix().casefold() for parent in relative.parents if parent.parts}
        if parents & self.files or (not is_directory and key in self.folders):
            raise ValueError(f'归档内文件与目录名称冲突：{name}')
        if key in self.seen:
            if self.seen[key] == identity:
                return None
            raise ValueError(f'归档内存在同名路径：{name}，请检查重名项或选择共同根目录')
        self.seen[key] = identity
        self.parents.update(parents)
        self.folders.update(parents)
        (self.folders if is_directory else self.files).add(key)
        return name


def iter_archive_entries(items, *, base_dir=None, exclude=(), files_only=False, stats=None):
    root = Path(base_dir).resolve() if base_dir else None
    if root is not None and not root.is_dir():
        raise ValueError('保留路径的根目录不存在')
    excluded = {Path(path).resolve() for path in exclude}
    names = ArchiveNames()

    def internal(name, *, folder=False):
        skip = internal_directory(name) if folder else temporary_file(name)
        if skip and stats is not None:
            stats['skippedInternal'] = stats.get('skippedInternal', 0) + 1
        return skip

    def claim(path, relative):
        metadata = path.lstat()
        if files_only and not stat.S_ISREG(metadata.st_mode):
            raise ValueError(f'归档重试只允许普通文件，请重新预览归档成员：{path}')
        if is_link(metadata) or not (stat.S_ISREG(metadata.st_mode) or stat.S_ISDIR(metadata.st_mode)):
            raise ValueError(f'只支持普通文件或目录，不归档链接：{path}')
        canonical = path.resolve()
        if canonical in excluded:
            return None
        if root is not None:
            try:
                relative = canonical.relative_to(root)
            except ValueError as exc:
                raise ValueError(f'输入不在保留路径的根目录中：{path}') from exc
        if not relative.parts:
            return None
        name = names.claim(relative.as_posix(), stat.S_ISDIR(metadata.st_mode), canonical)
        return (path, name) if name else None

    def walk_error(error):
        raise error

    for item in items:
        checkpoint()
        path = Path(os.path.abspath(item))
        if not path.exists():
            raise FileNotFoundError(f'路径不存在：{path}')
        if is_link(path.lstat()):
            raise ValueError(f'不能将链接作为归档来源：{path}')
        check_user_directory(path.parent)
        if internal_directory(path.name) or temporary_file(path.name):
            raise ValueError(f'请选择回收、历史和任务临时区之外的归档来源：{path}')
        if root is not None:
            try:
                path.resolve().relative_to(root)
            except ValueError as exc:
                raise ValueError(f'输入不在保留路径的根目录中：{path}') from exc
        # A queued retry must never enter the recursive branch, even when
        # a selected file has since been replaced by a directory.
        if files_only or path.is_file():
            entry = claim(path, Path(path.name))
            if entry:
                yield entry
            continue
        if not path.is_dir():
            raise ValueError(f'只支持普通文件或目录：{path}')
        for folder, child_dirs, child_files in os.walk(path, onerror=walk_error, followlinks=False):
            checkpoint()
            folder = Path(folder)
            child_dirs[:] = sorted(name for name in child_dirs if not internal(name, folder=True))
            child_files = sorted(name for name in child_files if not internal(name))
            for child in child_dirs:
                if is_link((folder / child).lstat()):
                    raise ValueError(f'目录内包含链接，请排除后再归档：{folder / child}')
            if not child_dirs and not child_files:
                entry = claim(folder, folder.relative_to(path.parent))
                if entry:
                    yield entry
            for filename in child_files:
                file_path = folder / filename
                entry = claim(file_path, file_path.relative_to(path.parent))
                if entry:
                    yield entry
