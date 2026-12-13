"""Deterministic plans shared by file previews, execution and queue retries."""
from __future__ import annotations

import errno
import hashlib
import json
import os
import shutil
import stat
from contextlib import suppress
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from api.core.context import checkpoint, record_inputs
from api.core.file_publish import no_replace
from api.core.file_search import (
    check_user_directory,
    file_matcher,
    internal_directory,
    is_link,
    parse_file_filters,
    temporary_file,
)
from api.core.outputs import atomic_output, numbered_sibling

_STALE = '文件、顺序或目标名称已变化，请重新预览后再执行'


def file_version(metadata):
    return metadata.st_dev, metadata.st_ino, metadata.st_size, metadata.st_mtime_ns, metadata.st_ctime_ns


def published_version(version):
    # Hard-link edits change ctime. Keep the identity, size and mtime opaque
    # so large filesystem identifiers never round-trip as JavaScript numbers.
    return hashlib.sha256(json.dumps(version[:4]).encode('ascii')).hexdigest()


def check_child(root, path, *, resolved_root=None):
    """Allow an alias for the chosen root, but no redirected descendants."""
    relative = path.relative_to(root)
    expected = root.resolve() if resolved_root is None else resolved_root
    if '..' in relative.parts or path.resolve() != expected / relative:
        raise ValueError(f'路径已改变或指向其他目录：{path}')


def checked_source(root, path, *, resolved_root=None):
    check_child(root, path, resolved_root=resolved_root)
    metadata = path.lstat()
    if not stat.S_ISREG(metadata.st_mode) or is_link(metadata):
        raise ValueError(f'来源不是普通文件：{path}')
    return metadata


def checked_copy(source, target, verify, hash_file=None, expected_digest=None):
    """Publish exactly the planned name. Never silently pick a new name late."""
    with atomic_output(target, allow_empty=True) as (temporary, final):
        if final != target.expanduser().absolute():
            raise FileExistsError(f'目标已被占用，未覆盖：{target}')
        verify()
        shutil.copy2(source, temporary)
        digest = hash_file(temporary) if hash_file else None
        if expected_digest is not None and digest != expected_digest:
            raise ValueError('复制内容与来源不一致，已保留原文件')
        verify()
        copied = file_version(temporary.lstat())[:4]
    # Publishing through a hard link changes ctime. Identity, length and
    # modification time must still describe the exact verified copy.
    if file_version(checked_source(final.parent, final))[:4] != copied:
        raise ValueError('复制目标已被替换，已保留原文件')
    return final, digest


class BatchVersions:
    """Account only for ctime changes observed from our own hard-link edits."""

    def __init__(self):
        self.current = {}

    def matches(self, expected, metadata):
        return file_version(metadata) == self.current.get(expected, expected)

    def _remember(self, expected, metadata):
        current = file_version(metadata)
        if metadata.st_ino and current[:4] == expected[:4]:
            self.current[expected] = current

    def unlink(self, path, expected, metadata):
        if os.name == 'nt' or metadata.st_nlink < 2:
            path.unlink()
            return
        # fstat after unlink observes the surviving aliases, without chasing
        # any path which another task might already have replaced.
        with path.open('rb') as handle:
            if not self.matches(expected, os.fstat(handle.fileno())) or not self.matches(expected, path.lstat()):
                raise ValueError(_STALE)
            path.unlink()
            self._remember(expected, os.fstat(handle.fileno()))

    def relocate(self, source, target, expected, verify):
        """Move on one volume without replacing a late arrival. False means cross-device."""
        metadata = verify()
        if not target.parent.is_dir():
            target.parent.mkdir(parents=True, exist_ok=True)
            metadata = verify()
        try:
            no_replace(source, target)
        except OSError as exc:
            if exc.errno == errno.EXDEV or getattr(exc, 'winerror', None) == 17:
                return False
            if isinstance(exc, FileExistsError):
                raise FileExistsError(f'目标已被占用，未覆盖：{target}') from exc
            raise
        if metadata is None or metadata.st_nlink > 1:
            with suppress(OSError):
                self._remember(expected, target.lstat())
        return True


def case_only_change(source, target):
    return (os.name == 'nt' and source == target and source.name != target.name
            and not target.is_symlink() and target.exists() and source.samefile(target))


def _occupied(target):
    return target.exists() or target.is_symlink()


@dataclass
class PlanRow:
    position: int
    source: Path
    action: str
    target: Path | None = None
    category: str = ''
    version: tuple = ()
    status: str = 'pending'
    reason: str = ''
    conflict_number: int | None = None

    @property
    def size(self):
        return self.version[2] if self.version else 0

    def fingerprint(self):
        # Never send nanosecond / inode integers across an imprecise JS Number.
        parent = str(self.target.parent.resolve()) if self.target else ''
        data = [self.position, self.action, str(self.source), self.version, str(self.target), parent, self.category]
        return hashlib.sha256(json.dumps(data).encode('ascii')).hexdigest()

    def record(self, preview=False):
        row = {'index': self.position, 'from': str(self.source), 'to': str(self.target or ''),
               'size': self.size, 'action': self.action, 'status': self.status, 'reason': self.reason}
        if self.category:
            row['category'] = self.category
        if preview and self.status == 'pending':
            row['fingerprint'] = self.fingerprint()
            if self.conflict_number and self.action in {'copy', 'move'}:
                row['conflictNumber'] = self.conflict_number
        return row


class TargetNames:
    """Virtual reservations include existing paths and earlier batch rows."""

    def __init__(self, root, *, resolved_root=None):
        self.root = root
        self.resolved_root = resolved_root
        self.reserved = set()
        self.next_number = {}

    def reserve(self, row, policy, *, approved_number=None):
        target = row.target
        if target is None:
            return
        if approved_number is not None:
            # A retry sees only unfinished inputs. Earlier, unselected files
            # may have reserved lower suffixes in the original preview.
            if policy == 'skip' or type(approved_number) is not int or approved_number < 2:
                raise ValueError(_STALE)
            target = numbered_sibling(target, f'_{approved_number}')
            row.target, row.reason = target, '同名，保留两份'
            policy = 'skip'
        check_child(self.root, target.parent, resolved_root=self.resolved_root)
        parent = target.parent
        while not parent.exists() and parent != self.root and parent != parent.parent:
            parent = parent.parent
        if parent.exists() and not parent.is_dir():
            raise ValueError('目标父路径不是目录')
        if row.action == 'rename' and case_only_change(row.source, target):
            row.reason = '仅调整大小写'
        elif row.action not in {'extract', 'archive'} and target == row.source:
            row.status, row.reason = 'skipped', '名称未改变' if row.action == 'rename' else '已在目标位置'
            return
        elif _occupied(target) or target in self.reserved:
            if policy == 'skip':
                row.status = 'skipped'
                row.reason = '与本批其他文件同名' if target in self.reserved else '目标已存在'
                return
            restoring = row.action == 'restore'
            suffix = '_restored_' if restoring else '_'
            first = 1 if restoring else 2
            # Different long stems may truncate to the same numbered name.
            key = numbered_sibling(target, f'{suffix}{first}')
            index = self.next_number.get(key, first)
            while True:
                checkpoint()
                candidate = key if index == first else numbered_sibling(target, f'{suffix}{index}')
                index += 1
                if candidate not in self.reserved and not _occupied(candidate):
                    break
            self.next_number[key] = index
            row.target = candidate
            row.conflict_number = index - 1
            row.reason = '同名，保留两份'
        self.reserved.add(row.target)


def reviewed_positions(review):
    if not isinstance(review, dict) or not isinstance(review.get('selected'), list):
        raise ValueError('预览记录无效，请重新预览')
    approved = {}
    for position, fingerprint in review['selected']:
        if type(position) is not int or position < 0 or position in approved or not isinstance(fingerprint, str):
            raise ValueError('文件选择无效，请重新预览')
        approved[position] = fingerprint
    if not approved:
        raise ValueError('请至少勾选一个可执行的文件')
    return approved


def plan_moment(options, review=None):
    """An approved preview owns its date. Resume other batches at their original local time."""
    raw = review.get('moment') if review is not None else options.get('_inputMoment')
    if review is None and raw in (None, ''):
        return datetime.now().replace(microsecond=0)
    try:
        return datetime.fromisoformat(str(raw))
    except (ValueError, TypeError) as exc:
        raise ValueError('原批次时间无效，请核对后重新预览') from exc


class FilePlan:
    """Only selected preview rows enter the task's input list and retry set."""

    def __init__(self, directory, options, action, target_dir=None):
        self.directory = directory
        self.options = options
        self.action = action
        self.target = target_dir
        self.dry_run = bool(options.get('dryRun', False))
        self.review = None if self.dry_run else options.get('review')
        self.filters = parse_file_filters(options)
        self.retry = self.filters.get('retry_inputs')
        self.skipped_links = 0
        self.skipped_internal = 0
        self.rows = []
        self.approved = {}
        self.versions = BatchVersions()
        self.excluded = None
        if action != 'restore':
            check_user_directory(directory)
        self.source_root = directory.resolve()
        self.destination_root = self.source_root
        if target_dir is not None:
            check_user_directory(target_dir)
            if target_dir.exists() and not target_dir.is_dir():
                raise ValueError(f'路径不是目录：{target_dir}')
            self.destination_root = target_dir.resolve()
            if self.source_root in self.destination_root.parents:
                self.excluded = directory / self.destination_root.relative_to(self.source_root)
        self.names = TargetNames(target_dir or directory, resolved_root=self.destination_root)
        if self.review is not None:
            self.approved = reviewed_positions(self.review)
        self.moment = plan_moment(options, self.review)

    def _sources(self):
        if self.retry is not None:
            # Preserve original root spelling for /var aliases and Windows short
            # paths. A retry never scans a folder for new candidate files.
            if not isinstance(self.retry, list):
                raise ValueError('重试文件清单无效，请重新预览')
            seen = set()
            for raw in self.retry:
                checkpoint()
                if not isinstance(raw, str) or not raw:
                    raise ValueError('重试文件路径无效，请重新预览')
                path = Path(raw)
                # Do not resolve the original path into a different source if
                # a former subdirectory was replaced with an in-tree link.
                try:
                    relative = path.absolute().relative_to(self.directory.absolute())
                except ValueError:
                    relative = path.absolute().relative_to(self.source_root)
                if (not relative.parts or any(internal_directory(part) for part in relative.parts)
                        or temporary_file(relative.name) or relative in seen):
                    raise ValueError('重试文件重复或位于保留目录，请重新预览')
                seen.add(relative)
                source = self.directory / relative
                check_child(self.directory, source, resolved_root=self.source_root)
                yield source
            return

        def on_error(error):
            raise error

        matches = file_matcher(self.filters)
        for parent, folders, names in os.walk(self.directory, onerror=on_error, followlinks=False):
            checkpoint()
            current = Path(parent)
            descend = []
            if self.filters['recursive']:
                for name in folders:
                    path = current / name
                    if internal_directory(name):
                        self.skipped_internal += 1
                        continue
                    if path == self.excluded:
                        continue
                    if is_link(path.lstat()):
                        self.skipped_links += 1
                        continue
                    descend.append(name)
            folders[:] = descend
            for name in names:
                checkpoint()
                if internal_directory(name) or temporary_file(name):
                    self.skipped_internal += 1
                    continue
                path = current / name
                metadata = path.lstat()
                if is_link(metadata):
                    self.skipped_links += 1
                elif stat.S_ISREG(metadata.st_mode) and matches(path, metadata):
                    yield path

    def build(self, destination=None, *, policy='skip', sources=None):
        files = list(self._sources() if sources is None else sources)
        if not files:
            raise ValueError('未匹配到任何文件，请检查筛选条件和输出目录')
        if self.retry is None:
            files.sort(key=lambda path: (str(path).casefold(), str(path)))
        original_order = self.options.get('_inputOrder') or {}
        positions = sorted(self.approved)
        numbers = {}
        if self.retry is not None and self.review is not None and self.action in {'copy', 'move'}:
            numbers = self.review.get('conflicts') or {}
            if not isinstance(numbers, dict):
                raise ValueError(_STALE)
        for offset, path in enumerate(files):
            checkpoint()
            order = int(original_order.get(str(path), offset)) if self.retry is not None else offset
            if self.review is not None and self.retry is not None:
                if order < 0 or order >= len(positions) or str(path) not in original_order:
                    raise ValueError(_STALE)
                order = positions[order]
            row = PlanRow(order, path, self.action)
            try:
                metadata = checked_source(self.directory, path, resolved_root=self.source_root)
                row.version = file_version(metadata)
                if destination:
                    row.target, row.category = destination(path, metadata, order)
                    self.names.reserve(row, policy, approved_number=numbers.get(str(order)))
            except (OSError, ValueError, OverflowError) as exc:
                row.status, row.reason = 'failed', str(exc)
            if self.review is not None:
                if order not in self.approved:
                    continue
                if row.status != 'pending' or row.fingerprint() != self.approved[order]:
                    raise ValueError(_STALE)
            self.rows.append(row)
        if self.review is not None and self.retry is None and len(self.rows) != len(self.approved):
            raise ValueError(_STALE)
        if not self.dry_run:
            # After all checks. A failed review must not turn into a less
            # restrictive directory retry in the queue.
            record_inputs((row.source for row in self.rows),
                          moment=self.moment.isoformat() if self.action == 'rename' else None)
        return self.rows

    def verify(self, row, *, cancellable=True):
        if cancellable:
            checkpoint()
        metadata = checked_source(self.directory, row.source, resolved_root=self.source_root)
        if not self.versions.matches(row.version, metadata):
            raise ValueError(_STALE)
        if row.target:
            check_child(self.target or self.directory, row.target.parent, resolved_root=self.destination_root)
        return metadata

    def relocate(self, row):
        return self.versions.relocate(row.source, row.target, row.version, lambda: self.verify(row))

    def details(self):
        return {'moment': self.moment.isoformat(), 'skippedLinks': self.skipped_links,
                'skippedInternal': self.skipped_internal, 'dryRun': self.dry_run}
