"""Publish a regular file or a staged folder without replacing an existing destination."""
from __future__ import annotations

import errno
import os
import stat
import sys
from contextlib import suppress
from functools import lru_cache
from pathlib import Path


@lru_cache(maxsize=1)
def _native_rename():
    """Use the system C library, never a hard-coded syscall or library path."""
    if sys.platform not in {'linux', 'darwin'}:
        return None
    try:
        import ctypes

        libc = ctypes.CDLL(None, use_errno=True)
        if sys.platform == 'linux':
            rename = libc.renameat2
            rename.argtypes = (ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint)
        else:
            rename = libc.renamex_np
            rename.argtypes = (ctypes.c_char_p, ctypes.c_char_p, ctypes.c_uint)
        rename.restype = ctypes.c_int
    except (AttributeError, ImportError, OSError):
        return None

    def move(source, target):
        old, new = os.fsencode(source), os.fsencode(target)
        if b'\0' in old or b'\0' in new:
            raise ValueError('文件路径不能包含空字符')
        if sys.platform == 'linux':
            # Linux UAPI: AT_FDCWD = -100, RENAME_NOREPLACE = 1.
            status = rename(-100, old, -100, new, 1)
        else:
            # Darwin sys/stdio.h: RENAME_EXCL = 4.
            status = rename(old, new, 4)
        if status == 0:
            return True
        error = ctypes.get_errno()
        if error in {errno.ENOSYS, errno.EINVAL, errno.ENOTSUP, errno.EOPNOTSUPP}:
            return False
        raise OSError(error, os.strerror(error), str(source), None, str(target))

    return move


def publish_folder(source: Path, target: Path) -> None:
    """Only move complete private trees where the OS guarantees no replacement."""
    before = source.lstat()
    if (not stat.S_ISDIR(before.st_mode)
            or getattr(before, 'st_file_attributes', 0) & getattr(stat, 'FILE_ATTRIBUTE_REPARSE_POINT', 0x400)):
        raise ValueError('不能发布链接或非目录项')
    if os.name == 'nt':
        os.rename(source, target)
        return
    native = _native_rename()
    if not native or not native(source, target):
        raise OSError(errno.ENOTSUP, '该磁盘无法安全保存整组文档和图片，请选择其他输出位置', str(target))


def no_replace(source: Path, target: Path) -> None:
    """Move on the same volume, or fail with the source intact on a conflict."""
    source, target = Path(source), Path(target)
    before = source.lstat()
    if (not stat.S_ISREG(before.st_mode)
            or getattr(before, 'st_file_attributes', 0) & getattr(stat, 'FILE_ATTRIBUTE_REPARSE_POINT', 0x400)):
        raise ValueError(f'不能移动链接或特殊文件：{source}')
    if os.name == 'nt':
        os.rename(source, target)
        return
    native = _native_rename()
    if native and native(source, target):
        return

    # Older systems may only provide atomic non-replacing hard links. Never
    # fall back to a check followed by an overwriting POSIX rename.
    if not before.st_ino:
        raise ValueError('当前磁盘无法核对文件身份，已保留源文件')
    try:
        os.link(source, target, follow_symlinks=False)
    except OSError as exc:
        if exc.errno in {errno.EPERM, errno.ENOTSUP, errno.EOPNOTSUPP}:
            raise OSError(exc.errno, '目标磁盘不支持或不允许防覆盖移动，已保留源文件', str(target)) from exc
        raise
    try:
        current = source.lstat()
        linked = target.lstat()
        if (not os.path.samestat(before, current) or not os.path.samestat(current, linked)
                or current.st_size != before.st_size or current.st_mtime_ns != before.st_mtime_ns):
            raise ValueError('移动期间文件已改变，未移除源文件')
        source.unlink()
    except (OSError, ValueError):
        # Roll back only the extra hard link while the original is intact.
        with suppress(OSError):
            if os.path.samestat(before, source.lstat()) and os.path.samestat(before, target.lstat()):
                target.unlink()
        raise
