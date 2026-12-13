"""Bridge a single PPX drop to the component that requested the paths."""
from __future__ import annotations

import json
import logging
import re
import stat
import sys
import threading
import time
from collections import Counter
from pathlib import Path

from webview.dom import DOMEventHandler

logger = logging.getLogger(__name__)
_REQUEST_ID = re.compile(r'ppx-\d{1,18}-\d{1,12}')


def _valid_request(request_id, files):
    return (isinstance(request_id, str) and _REQUEST_ID.fullmatch(request_id)
            and isinstance(files, list) and bool(files)
            and all(isinstance(file, dict) and isinstance(file.get('name'), str) for file in files))


def _verified_path(raw, file):
    try:
        path = Path(raw) if isinstance(raw, str) else None
        if not path or not path.is_absolute() or path.name != file['name']:
            return None
        info = path.stat()
        modified = file.get('lastModified')
        if (stat.S_ISREG(info.st_mode) and info.st_size == file.get('size')
                and isinstance(modified, (int, float))
                and abs(info.st_mtime_ns // 1_000_000 - modified) <= 1):
            return str(path)
    except (OSError, ValueError):
        pass
    return None


def _reply(window, request_id, files, raw_paths):
    # A missing item must never shift a later file into a different slot.
    paths = ([_verified_path(raw, file) for raw, file in zip(raw_paths, files, strict=False)]
             if len(raw_paths) == len(files) else [])
    detail = json.dumps({'id': request_id, 'paths': paths}, ensure_ascii=True)
    try:
        window.evaluate_js("window.dispatchEvent(new CustomEvent('ppx-file-paths', {detail:" + detail + "}))")
    except Exception:
        logger.debug('Dropping files was interrupted by a window change')


def _attach_webview2(window):
    """Read the ordered native objects before any basename matching or URL decoding."""
    from System import Action

    native = window.native
    view = native.webview
    lock = threading.Lock()
    pending = None

    def ppx_prepare_file_drop(request_id, files):
        nonlocal pending
        if not _valid_request(request_id, files):
            return False
        with lock:
            now = time.monotonic()
            if pending and now < pending[0]:
                return False
            pending = (now + 5, request_id, files)
        return True

    def receive(_sender, args):
        nonlocal pending
        try:
            with lock:
                if not pending or args.get_WebMessageAsJson() != '"FilesDropped"':
                    return
                (expires, request_id, files), pending = pending, None
            if time.monotonic() >= expires:
                return
            paths = [getattr(item, 'Path', None) for item in (args.get_AdditionalObjects() or [])]
            # The event runs on the UI thread. File metadata and the JS reply must not.
            threading.Thread(target=_reply, args=(window, request_id, files, paths), daemon=True).start()
        except Exception:
            logger.debug('WebView2 could not supply the dropped files', exc_info=True)

    def subscribe():
        view.WebMessageReceived += receive

    native.Invoke(Action(subscribe))
    window.expose(ppx_prepare_file_drop)


def attach_file_drop(window):
    def receive(event):
        request_id = event.get('ppxDropId')
        files = (event.get('dataTransfer') or {}).get('files')
        if not _valid_request(request_id, files):
            return
        # Older DOM backends associate paths by basename. Refuse ambiguous matches.
        counts = Counter(file['name'] for file in files)
        paths = [file.get('pywebviewFullPath') if counts[file['name']] == 1 else None for file in files]
        _reply(window, request_id, files, paths)

    try:
        if sys.platform == 'win32':
            # pywebview 5.4 caches FilesDropped only for DOM drop listeners.
            # Keep these two transports exclusive, including after page reloads.
            if not getattr(window, 'ppx_drop_bound', False):
                _attach_webview2(window)
                window.ppx_drop_bound = True
            return
        window.dom.document.events.drop += DOMEventHandler(receive, prevent_default=True)
    except Exception:
        logger.debug('Native drop unavailable, use the file picker', exc_info=True)
