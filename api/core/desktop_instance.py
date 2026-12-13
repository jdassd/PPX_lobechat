"""Coordinate desktop starts per data directory, independent of operation workers."""
from __future__ import annotations

import atexit
import json
import os
import re
import sqlite3
import threading
import time
import uuid
from collections import deque
from pathlib import Path

from api.core.restore_access import _busy
from api.core.restore_plan import restore_dir, store_json

_REQUEST = re.compile(r'open-\d{16,22}-[0-9a-f]{32}\.json')
_MAX_FILES = 10000
_MAX_CHECKS = 4


def _launch_arguments(arguments):
    """Preserve the launcher's working directory without touching a network share."""
    files = []
    seen = set()
    for value in arguments or ():
        try:
            if not value:
                continue
            raw = str(Path(value).expanduser().absolute())
            identity = os.path.normcase(raw)
            if identity not in seen:
                files.append(raw)
                seen.add(identity)
        except (OSError, RuntimeError, TypeError, ValueError):
            continue
        if len(files) >= _MAX_FILES:
            break
    return files


def launch_paths(arguments):
    """Resolve aliases and admit only real files on a background thread."""
    files = {}
    for value in arguments or ():
        try:
            path = Path(value).expanduser().resolve(strict=True)
            if path.is_file():
                files.setdefault(os.path.normcase(str(path)), str(path))
        except (OSError, RuntimeError, TypeError, ValueError):
            continue
        if len(files) >= _MAX_FILES:
            break
    return list(files.values())


class DesktopInstance:
    """One scheduler, task queue and in-memory snapshot may write a given profile."""

    def __init__(self, app_data):
        self._root = restore_dir(app_data, create=True) / 'launch'
        if self._root.is_symlink() or self._root.resolve() != self._root:
            raise ValueError('打开文件请求目录不能是重定向目录')
        self._root.mkdir(mode=0o700, exist_ok=True)
        self._lock = threading.Lock()
        self._closed = threading.Event()
        self._wake = threading.Event()
        self._ready = deque()
        self._claimed = set()
        self._accepted = set()
        self._listening_since = None
        self._minimized = threading.Event()

    def start_or_forward(self, arguments):
        files = _launch_arguments(arguments)
        # Reserve the writer of an otherwise empty database. This transaction
        # never holds a lock on the restore marker or any user data. SQLite
        # releases it on process exit even if no close handler ran.
        path = self._root / 'owner.sqlite3'
        if path.is_symlink() or path.resolve() != path:
            raise ValueError('桌面实例锁不能是重定向文件')
        connection = sqlite3.connect(path, isolation_level=None, timeout=0.4)
        forwarded = None
        owner = False
        # A closing desktop can still hold the writer while its workers stop.
        # Keep the second start alive until receipt or release. If the owner is
        # busy for longer, leave its queued request intact for later delivery.
        deadline = time.monotonic() + 20
        try:
            while True:
                try:
                    connection.execute('BEGIN IMMEDIATE')
                except sqlite3.OperationalError as exc:
                    if not _busy(exc):
                        raise
                    if forwarded is None:
                        forwarded = self._root / f'open-{time.time_ns()}-{uuid.uuid4().hex}.json'
                        store_json(forwarded, {'files': files})
                    elif not forwarded.exists() or time.monotonic() >= deadline:
                        return False
                    continue
                # The former owner may have acknowledged just before it exited.
                if forwarded and not forwarded.exists():
                    return False
                if files or forwarded:
                    request_id = forwarded.name if forwarded else uuid.uuid4().hex
                    self._check_files(request_id, files, initial=True)
                atexit.register(connection.close)
                owner = True
                return True
        finally:
            if not owner:
                connection.close()

    def _check_files(self, identity, files, *, initial=False):
        """One unavailable volume must not hold the bridge lock or the next launch."""
        def check():
            verified = launch_paths(files)
            with self._lock:
                if self._closed.is_set():
                    return
                # A slow initial share may return after the user has started
                # working. Append those files without switching the active tool.
                early = self._listening_since is None or time.monotonic() - self._listening_since < 2
                self._ready.append({
                    'id': identity, 'files': verified, 'initial': initial and early,
                    'skippedCount': len(files) - len(verified),
                })
            self._wake.set()

        with self._lock:
            self._claimed.add(identity)
        try:
            threading.Thread(target=check, daemon=True, name='ppx-launch-check').start()
        except RuntimeError:
            with self._lock:
                self._claimed.discard(identity)
            raise

    def _flush_accepted(self):
        with self._lock:
            accepted = list(self._accepted)
        for identity in accepted:
            try:
                (self._root / identity).unlink(missing_ok=True)
            except OSError:
                continue  # A temporary sharing violation must not block later requests.
            with self._lock:
                self._accepted.discard(identity)

    def _scan(self):
        self._flush_accepted()
        with self._lock:
            capacity = _MAX_CHECKS - len(self._claimed)
            known = self._claimed | self._accepted
        if capacity <= 0:
            return
        for path in sorted(self._root.glob('open-*.json')):
            if self._closed.is_set() or capacity <= 0:
                break
            if path.name in known or not _REQUEST.fullmatch(path.name):
                continue
            try:
                if path.is_symlink() or path.resolve().parent != self._root or not path.is_file():
                    continue
                info = path.stat()
                if time.time() - info.st_mtime > 86400:
                    path.unlink(missing_ok=True)
                    continue
                if info.st_size > 16 * 1024 * 1024:
                    continue
                record = json.loads(path.read_text(encoding='utf-8'))
                files = record.get('files') if isinstance(record, dict) else None
                if (not isinstance(files, list) or len(files) > _MAX_FILES
                        or not all(isinstance(item, str) and Path(item).is_absolute() for item in files)):
                    continue
                self._check_files(path.name, files)
                capacity -= 1
            except (OSError, ValueError, RuntimeError):
                continue

    def receive(self, accepted=''):
        """Acknowledge only the request that this bridge returned, never a caller's path."""
        with self._lock:
            if self._closed.is_set():
                return {}
            if accepted and self._ready and accepted == self._ready[0]['id']:
                identity = self._ready.popleft()['id']
                self._claimed.discard(identity)
                if _REQUEST.fullmatch(identity):
                    self._accepted.add(identity)
                self._wake.set()
            return self._ready[0] if self._ready else {}

    def listen(self, window):
        with self._lock:
            if self._listening_since is not None:
                return
            self._listening_since = time.monotonic()
        window.events.minimized += lambda *_: self._minimized.set()
        window.events.restored += lambda *_: self._minimized.clear()
        threading.Thread(target=self._notify, args=(window,), daemon=True, name='ppx-launch').start()

    def _notify(self, window):
        announced = ''
        while not self._closed.is_set():
            self._wake.clear()
            try:
                self._scan()
                with self._lock:
                    request = self._ready[0] if self._ready else None
                if not request or self._closed.is_set():
                    continue
                if not request['initial'] and request['id'] != announced:
                    announced = request['id']
                    if self._minimized.is_set():
                        window.restore()
                    window.show()
                # Paths never enter a script or page URL. The front end
                # retrieves them through the desktop bridge after it is ready.
                window.evaluate_js("window.dispatchEvent(new Event('ppx-open-files'))")
            except Exception:
                # A page reload or a not-yet-ready bridge can be retried.
                continue
            finally:
                self._wake.wait(1.0)

    def stop(self):
        self._closed.set()
        self._wake.set()
        self._flush_accepted()
