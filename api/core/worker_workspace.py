"""Temporary storage allocated and reclaimed by the desktop, never by path from a worker."""
from __future__ import annotations

import logging
import os
import re
import secrets
import shutil
import stat
import tempfile
import time
from pathlib import Path

_LOG = logging.getLogger(__name__)
_CONVERSIONS = {'format_center_convert', 'format_center_images_to_pdf', 'format_center_merge_pdfs'}
_REPARSE = getattr(stat, 'FILE_ATTRIBUTE_REPARSE_POINT', 0x400)


def _identity(path):
    info = path.lstat()
    if (not stat.S_ISDIR(info.st_mode) or path.resolve(strict=True) != path
            or getattr(info, 'st_file_attributes', 0) & _REPARSE):
        raise ValueError('临时目录已变为链接或重定向目录')
    return info.st_dev, info.st_ino


class _OwnedDirectory:
    """A new private directory with a sibling receipt outside the worker's data."""

    def __init__(self, parent):
        parent = Path(parent or tempfile.gettempdir()).resolve(strict=True)
        self.secret = secrets.token_bytes(32)
        self.root = Path(tempfile.mkdtemp(prefix='.ppx-job-', dir=parent))
        self.data = self.root / 'work'
        self.receipt = self.root / '.owner'
        created_receipt = False
        try:
            self.identity = _identity(self.root)
            self.data.mkdir(mode=0o700)
            self.data_identity = _identity(self.data)
            with self.receipt.open('xb') as stream:
                created_receipt = True
                stream.write(self.secret)
        except Exception as exc:
            # No worker has received this directory. Only remove our receipt
            # and empty folders, even if the disk filled during setup.
            try:
                if _identity(self.root) != getattr(self, 'identity', None):
                    raise ValueError('目录已变化')
                if created_receipt:
                    self.receipt.unlink(missing_ok=True)
                if self.data.exists() and _identity(self.data) == getattr(self, 'data_identity', None):
                    self.data.rmdir()
                self.root.rmdir()
            except (OSError, ValueError, RuntimeError):
                raise RuntimeError(f'无法初始化临时目录，已保留 {self.root}（{exc}）') from exc
            raise

    def verify(self):
        if (_identity(self.root) != self.identity or _identity(self.data) != self.data_identity
                or set(self.root.iterdir()) != {self.receipt, self.data}):
            raise ValueError('临时目录已被替换或多出其他文件')
        marker = self.receipt.lstat()
        if (not stat.S_ISREG(marker.st_mode) or marker.st_size != len(self.secret)
                or self.receipt.resolve(strict=True) != self.receipt
                or not secrets.compare_digest(self.receipt.read_bytes(), self.secret)):
            raise ValueError('无法验证临时目录的所有权')

    def remove(self):
        self.verify()
        if not self.identity[1] or not self.data_identity[1]:
            raise ValueError('文件系统未提供可验证的目录编号')
        # A converter may have created a link, junction or mount under its own
        # workspace. Do not walk redirected trees or change their permissions.
        pending = [self.data]
        while pending:
            for child in pending.pop().iterdir():
                info = child.lstat()
                if (getattr(info, 'st_file_attributes', 0) & _REPARSE
                        or info.st_dev != self.data_identity[0] or stat.S_ISLNK(info.st_mode)):
                    raise ValueError('临时内容包含重定向路径')
                if stat.S_ISDIR(info.st_mode):
                    if os.path.ismount(child):
                        raise ValueError('临时内容包含其他挂载点')
                    pending.append(child)
        self.verify()
        shutil.rmtree(self.data)
        self.receipt.unlink()
        self.root.rmdir()


class WorkerWorkspace:
    """Keep the default scratch area separate from same-volume output staging."""

    def __init__(self, method, args):
        self.method = method
        self.options = args[0] if args and isinstance(args[0], dict) else {}
        self.folders = {}
        self._deferred = []
        self._warnings = []
        self.stopped = True
        self.busy = False
        self._active = 0
        self._observed = set()
        self._seen_current = False
        self._next_check = 0

    def process_event(self, process, state):
        if state == 'started':
            self._active += 1
            self._seen_current = False
            self.observe(process, force=True)
        elif state in ('stopped', 'uncertain'):
            self._active = max(0, self._active - 1)
            if state == 'uncertain':
                self.busy = True

    def observe(self, process, *, force=False):
        """Remember descendants of our live Popen, including their creation times.

        A native helper can outlive a crashing worker. These identities only veto
        deletion. No signal is sent based on an event or a remembered process ID.
        """
        if not self._active or (not force and time.monotonic() < self._next_check):
            return
        self._next_check = time.monotonic() + 0.5
        if process.poll() is not None:
            return
        try:
            import psutil
            parent = psutil.Process(process.pid)
            if process.poll() is not None:
                return
            children = parent.children(recursive=True)
            if children:
                self._seen_current = True
                self._observed.update(children)
        except Exception:
            # An orderly completion event can still confirm the helper exited.
            self._seen_current = False

    def finish(self, stopped):
        self.stopped = stopped
        if self._active and not self._seen_current:
            self.busy = True
        if not self._children_gone():
            self.busy = True

    def _children_gone(self):
        try:
            self._observed = {child for child in self._observed if child.is_running()}
            return not self._observed
        except Exception:
            return False

    def _reserve(self, key, parent=None):
        if key not in self.folders:
            self.folders[key] = _OwnedDirectory(parent)
        folder = self.folders[key]
        folder.verify()
        return str(folder.data)

    def default(self):
        # These workers also use tempfile directly (e.g. LibreOffice profiles).
        # Never create a folder before a directory-based archive was enumerated.
        if (self.method in _CONVERSIONS or self.method in {'word_split', 'word_cut', 'pdf_to_word'}
                or self.method.startswith('video_')):
            return self._reserve('default')
        return None

    def staging(self):
        # Requests carry no path. Resolve only the desktop's own operation
        # arguments, after the worker has validated and created the destination.
        if 'staging' in self.folders:
            raise ValueError('前一个临时目录仍在使用中')
        if self.method in _CONVERSIONS:
            from api.format_center import _output_directory
            parent = _output_directory(self.options)
        elif self.method == 'file_decompress':
            from api.core.file_archives import extraction_directory
            parent = extraction_directory(self.options)
        elif self.method == 'file_compress':
            parent = None
        else:
            raise ValueError('此任务不需要输出临时目录')
        return self._reserve('staging', parent)

    def release_staging(self):
        """Reclaim each completed conversion before the next large input."""
        folder = self.folders.pop('staging', None)
        if folder is None:
            return
        if not self._active and not self.busy and self._children_gone():
            try:
                folder.remove()
                return
            except (OSError, ValueError, RuntimeError):
                pass
        self._deferred.append(folder)

    def remove_temporary_file(self, raw):
        """Only individually announced temporary siblings of an atomic output."""
        path = Path(raw)
        if not path.is_absolute() or not re.fullmatch(r'\..+\.[0-9a-f]{32}\.tmp.*', path.name):
            return
        if any(path.is_relative_to(folder.root) for folder in [*self._deferred, *self.folders.values()]):
            return  # Covered by ownership checks for the whole workspace.
        try:
            info = path.lstat()
            if (not self.stopped or self.busy or not stat.S_ISREG(info.st_mode)
                    or getattr(info, 'st_file_attributes', 0) & _REPARSE):
                raise ValueError('无法确认文件状态或处理进程是否已停止')
            path.unlink()
        except FileNotFoundError:
            return
        except (OSError, ValueError) as exc:
            self._warnings.append(f'保留了未能安全清理的临时文件 {path}（{exc}）')

    def cleanup(self):
        warnings = self._warnings
        for folder in [*self._deferred, *self.folders.values()]:
            try:
                if not self.stopped or self.busy:
                    raise ValueError('未确认所有处理进程均已停止')
                folder.remove()
            except (OSError, ValueError, RuntimeError) as exc:
                message = f'保留了未能安全清理的临时目录 {folder.root}（{exc}）'
                warnings.append(message)
        for warning in warnings:
            _LOG.warning('%s', warning)
        return warnings
