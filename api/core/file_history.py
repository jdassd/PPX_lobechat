"""Durable, linear-size history for renaming and classification.

The same .json path holds an append-only stream while a batch is running, then
the usual portable JSON manifest. A crash never requires tracking a sidecar.
"""
from __future__ import annotations

import json
import os
import stat
import threading
from contextlib import contextmanager
from pathlib import Path

from api.core.context import checkpoint
from api.core.file_batch import check_child, checked_source
from api.core.file_search import is_link
from api.core.journal import save_manifest

_HEADER = b'{"ppxJournal":1,'
_active = set()
_lock = threading.Lock()


@contextmanager
def inventory_lock(directory):
    """Serialize inventory edits across windows. Never lock a replaced JSON inode."""
    directory.mkdir(parents=True, exist_ok=True)
    token = directory / '.ppx-mutation.lock'
    check_child(directory, token)
    # Keep one stable, empty token in the managed directory. Unlinking it on
    # release could allow two editors to hold locks on different inodes.
    with token.open('a+b') as stream:
        metadata = token.lstat()
        if (not stat.S_ISREG(metadata.st_mode) or is_link(metadata) or metadata.st_nlink != 1
                or not os.path.samestat(metadata, os.fstat(stream.fileno()))):
            raise ValueError('操作记录锁路径已改变，未修改文件')
        try:
            if os.name == 'nt':
                import msvcrt
                stream.seek(0)
                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise ValueError('其他窗口正在更新操作记录，或磁盘不支持文件锁，请稍后再试') from exc
        # Closing the descriptor releases the OS lock, including on process exit.
        yield


@contextmanager
def _exclusive(path, *, editing=False):
    identity = path.resolve()
    with _lock:
        if identity in _active:
            raise ValueError('该批次仍在处理，请稍后再试')
        _active.add(identity)
    try:
        managed = path.parent.parent.name == '.ppx_history'
        if editing and path.parent.name == 'image-rename':
            from pyapp.config.config import Config
            managed = path.parent.resolve() == Path(Config.appDataDir).resolve() / 'image-rename'
        if editing and managed:
            with inventory_lock(path.parent):
                yield
        else:
            yield
    finally:
        with _lock:
            _active.discard(identity)


class MappingJournal:
    """Sync intent before changing a file and sync its outcome before the next."""

    def __init__(self, path, manifest):
        self.path = Path(path)
        self.manifest = manifest
        self.stream = None
        self.write_failure = None

    def _append(self, data):
        line = json.dumps(data, separators=(',', ':')).encode('ascii') + b'\n'
        try:
            self.stream.write(line)
            self.stream.flush()
            os.fsync(self.stream.fileno())
        except OSError as exc:
            self.write_failure = exc
            raise

    def before(self, record):
        if self.write_failure:
            raise OSError('操作记录无法写入，未更改此文件') from self.write_failure
        if self.stream is None:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.stream = self.path.open('xb')
            self._append({'ppxJournal': 1, **self.manifest})
        mappings = self.manifest['mappings']
        self._append([len(mappings), record])
        mappings.append(record)

    def after(self, record):
        mappings = self.manifest['mappings']
        if mappings and mappings[-1] is record:
            self._append([len(mappings) - 1, record])

    @contextmanager
    def writing(self, enabled=True):
        if not enabled:
            yield self
            return
        with _exclusive(self.path, editing=True):
            try:
                yield self
            finally:
                if self.stream is not None:
                    self.stream.close()
                    # Atomic replacement also covers normal cancellation.
                    save_manifest(self.path, self.manifest)


def _load(path):
    checked_source(path.parent, path)
    with path.open('rb') as stream:
        first = stream.readline()
        if not first.startswith(_HEADER):
            payload = json.loads(first + stream.read())
        else:
            payload = json.loads(first)
            payload.pop('ppxJournal')
            mappings = payload['mappings']
            if not isinstance(mappings, list):
                raise ValueError('操作历史格式无效')
            for line in stream:
                checkpoint()
                if not line.endswith(b'\n'):
                    # A power loss can interrupt just the final append.
                    break
                position, record = json.loads(line)
                if type(position) is not int or position < 0 or position > len(mappings):
                    raise ValueError('操作历史中的文件顺序无效')
                if position == len(mappings):
                    mappings.append(record)
                else:
                    mappings[position] = record
            payload['interrupted'] = True
    if (not isinstance(payload, dict) or not isinstance(payload.get('mappings'), list)
            or any(not isinstance(row, dict) for row in payload['mappings'])):
        raise ValueError('操作历史格式无效')
    if payload.get('id') and payload['id'] != path.stem:
        raise ValueError('批次编号与操作记录不一致')
    return payload


def mapping_completed(row):
    """Older manifests omitted status on completed mappings."""
    return row.get('status', 'done') in ('done', 'success')


@contextmanager
def edit_history(path, *, retire_rename=False):
    """Save partial progress, including on cancellation, while holding the batch lock."""
    with _exclusive(path, editing=True):
        manifest = _load(path)
        previous = [row.get('status') for row in manifest['mappings']]
        try:
            yield manifest
        finally:
            if previous != [row.get('status') for row in manifest['mappings']]:
                save_manifest(path, manifest)
        # Retire only an ordinary, fully undone rename. Keep evidence when a
        # missing output was reconciled against an existing original.
        if retire_rename and manifest['mappings'] and all(
            row.get('status') == 'undone' and 'undoVerifiedAt' not in row for row in manifest['mappings']
        ):
            path.unlink(missing_ok=True)


def list_history(root, kind, limit):
    records, errors = [], []
    if not root.is_dir():
        return records, errors
    files = []
    for path in root.glob('*.json'):
        checkpoint()
        try:
            files.append((checked_source(root, path).st_mtime, path))
        except (OSError, ValueError) as exc:
            errors.append({'id': path.stem, 'error': str(exc)})
    for modified, path in sorted(files, reverse=True):
        checkpoint()
        try:
            with _exclusive(path):
                payload = _load(path)
            rows = payload['mappings']
            done = sum(mapping_completed(row) for row in rows)
            pending = sum(row.get('status') == 'pending' for row in rows)
            failed = sum(row.get('status') == 'failed' for row in rows)
            if not done and not pending:
                continue
            operation = payload.get('operation') or ('copy' if payload.get('copyMode') else 'rename')
            examples = []
            for row in rows:
                if mapping_completed(row) or row.get('status') == 'pending':
                    examples.append({'from': row.get('from'), 'to': row.get('to')})
                    if len(examples) == 3:
                        break
            records.append({'transactionId': path.stem, 'kind': kind, 'operation': operation,
                            'examples': examples, 'targetDir': payload.get('targetDir'),
                            'createdAt': float(payload.get('createdAt') or modified),
                            'completed': done, 'pending': pending, 'failed': failed,
                            'interrupted': bool(payload.get('interrupted') or pending)})
            if len(records) >= limit:
                break
        except (OSError, ValueError, KeyError, TypeError) as exc:
            errors.append({'id': path.stem, 'error': str(exc)})
    return records, errors
