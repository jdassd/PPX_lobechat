"""Safe output allocation and atomic file publication."""
from __future__ import annotations

import os
import stat
import threading
import uuid
from contextlib import contextmanager
from pathlib import Path

from api.core.file_publish import no_replace

_lock = threading.RLock()
_reserved: set[str] = set()


def name_length(name: str) -> int:
    """Component size used by the rename preview and the publishing step."""
    if os.name == 'nt':
        return len(name.encode('utf-16-le', errors='surrogatepass')) // 2
    return len(os.fsencode(name))


def generated_name(stem: str, marker: str, suffix: str = '') -> str:
    """Fit a generated component without losing its page/group marker or format."""
    tail = marker + suffix
    remaining = 255 - name_length(tail)
    if remaining < 1:
        raise ValueError('编号或扩展名过长，请缩短输出名称')
    stem = stem[:remaining]
    if name_length(stem) > remaining:
        # Cut at a character boundary, never inside a multibyte sequence or surrogate pair.
        low, high = 0, len(stem)
        while low < high:
            middle = (low + high + 1) // 2
            if name_length(stem[:middle]) <= remaining:
                low = middle
            else:
                high = middle - 1
        stem = stem[:low]
    if not stem:
        raise ValueError('文件名过长，无法保留名称和编号')
    return stem + tail


def numbered_sibling(target: Path, marker: str) -> Path:
    return target.with_name(generated_name(target.stem, marker, target.suffix))


def unique_path(path: Path | str) -> Path:
    target = Path(path).expanduser().absolute()
    target.parent.mkdir(parents=True, exist_ok=True)
    with _lock:
        candidate = target
        index = 2
        while candidate.exists() or candidate.is_symlink() or os.path.normcase(str(candidate)) in _reserved:
            candidate = numbered_sibling(target, f'_{index}')
            index += 1
        return candidate


@contextmanager
def atomic_output(path: Path | str, *, allow_empty=False):
    """Yield a temporary sibling and final path; never replace existing user files."""
    from api.core.context import checkpoint, current_context, publish_output
    context = current_context()
    with _lock:
        final = unique_path(path)
        identity = os.path.normcase(str(final))
        # The engine needs the format extension, not a second copy of a long
        # original name. Only byte-for-byte copies can have very long suffixes.
        prefix = f'.ppx.{uuid.uuid4().hex}.tmp'
        name = prefix + final.suffix
        temporary = final.with_name(name if name_length(name) <= 255 else prefix)
        _reserved.add(identity)
    try:
        if context:
            context.emit(temporaryPath=str(temporary))
        yield temporary, final
        checkpoint()
        try:
            info = temporary.lstat()
        except FileNotFoundError as exc:
            raise ValueError('处理引擎未生成输出文件') from exc
        if (not stat.S_ISREG(info.st_mode) or (info.st_size == 0 and not allow_empty)
                or getattr(info, 'st_file_attributes', 0) & getattr(stat, 'FILE_ATTRIBUTE_REPARSE_POINT', 0x400)):
            raise ValueError('处理引擎未生成有效输出文件')
        # Publish in the same directory without overwriting a late arrival.
        no_replace(temporary, final)
        publish_output(final)
    finally:
        try:
            temporary.unlink(missing_ok=True)
            if context:
                context.emit(temporaryRemoved=str(temporary))
        finally:
            with _lock:
                _reserved.discard(identity)


def output_asset(path: str | Path) -> dict:
    value = Path(path)
    try:
        info = value.stat()
    except (OSError, ValueError):
        info = None
    is_file = info is not None and stat.S_ISREG(info.st_mode)
    return {
        'path': str(value), 'name': value.name,
        'kind': 'directory' if info is not None and stat.S_ISDIR(info.st_mode) else 'file',
        'exists': info is not None,
        'size': info.st_size if is_file else None,
        # A decimal string preserves nanoseconds across the JavaScript bridge.
        'modified': str(info.st_mtime_ns) if is_file else None,
    }


def write_output(path, writer, *, allow_empty=False):
    with atomic_output(path, allow_empty=allow_empty) as (temporary, final):
        writer(temporary)
    return final
