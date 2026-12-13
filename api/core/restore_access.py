"""Coordinate use of one desktop profile across processes without locking user databases."""
from __future__ import annotations

import atexit
import sqlite3
import time
from contextlib import closing, contextmanager

from api.core.restore_plan import restore_dir


def _open(root):
    path = root / 'desktop-use.sqlite3'
    if path.is_symlink() or path.resolve() != path:
        raise ValueError('应用数据使用锁不能是符号链接或重定向文件')
    return sqlite3.connect(path, isolation_level=None, timeout=0.25)


def _busy(exc):
    # Python 3.10 does not yet expose sqlite_errorname.
    return ((getattr(exc, 'sqlite_errorname', '') or '').startswith(('SQLITE_BUSY', 'SQLITE_LOCKED'))
            or str(exc) == 'database is locked')


def _check_mode(connection):
    # WAL permits readers during BEGIN EXCLUSIVE. This file is deliberately
    # separate from the WAL-enabled workbench and contains no application data.
    if connection.execute('PRAGMA journal_mode').fetchone()[0].lower() != 'delete':
        raise ValueError('应用数据使用锁的日志模式异常，无法安全恢复')


def _begin_use(connection):
    while True:
        try:
            connection.execute('BEGIN')
            # BEGIN is deferred. An actual read holds SHARED until close.
            connection.execute('SELECT 1 FROM sqlite_master LIMIT 1').fetchone()
            _check_mode(connection)
            return
        except sqlite3.OperationalError as exc:
            connection.rollback()
            if not _busy(exc):
                raise
            # Another process is applying a restore. Do not start database
            # services until it has finished, even for a large archive.
            time.sleep(0.15)


def hold_desktop_use(app_data):
    """Keep the read transaction alive throughout this desktop process."""
    connection = _open(restore_dir(app_data, create=True))
    try:
        _begin_use(connection)
    except BaseException:
        connection.close()
        raise
    atexit.register(connection.close)


@contextmanager
def exclusive_restore(root):
    with closing(_open(root)) as connection:
        try:
            connection.execute('BEGIN EXCLUSIVE')
        except sqlite3.OperationalError as exc:
            if not _busy(exc):
                raise
            connection.rollback()
            # If a second startup won the race, wait and recheck the marker.
            _begin_use(connection)
            yield False
        else:
            _check_mode(connection)
            yield True


@contextmanager
def update_restore_marker(app_data):
    """A single reserved writer can change pending markers while desktops are open."""
    root = restore_dir(app_data, create=True)
    with closing(_open(root)) as connection:
        try:
            connection.execute('BEGIN IMMEDIATE')
        except sqlite3.OperationalError as exc:
            if not _busy(exc):
                raise
            raise ValueError('其他窗口正在更新恢复安排，请稍后刷新状态') from exc
        _check_mode(connection)
        yield root
