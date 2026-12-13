"""Isolated processing worker, usable from Python and frozen desktop executables."""
from __future__ import annotations

import contextlib
import json
import queue
import secrets
import subprocess
import sys
import tempfile
import threading
import time
from collections import deque
from pathlib import Path

from api.core.context import TaskCancelled, TaskContext, checkpoint, stop_process, task_context
from api.core.export_resume import merge_publications
from api.core.worker_workspace import WorkerWorkspace

ISOLATED_PREFIXES = ('image_', 'pdf_', 'word_', 'excel_', 'ocr_', 'video_', 'format_center_', 'seal_', 'document_index_build', 'file_compress', 'file_decompress')


class _WorkerInterrupted(RuntimeError):
    error_code = 'INTERRUPTED'


class _WorkerStopped(TaskCancelled):
    error_code = 'INTERRUPTED'


class _WorkerTimeout(TimeoutError):
    error_code = 'INTERRUPTED'


def is_regex_replacement(method, args):
    if method != 'text_batch_replace' or not isinstance(args, (list, tuple)) or not args or not isinstance(args[0], dict):
        return False
    rules = args[0].get('rules')
    return isinstance(rules, list) and any(
        isinstance(rule, dict) and rule.get('enabled', True) and rule.get('regex')
        and (rule.get('search') or rule.get('pattern')) for rule in rules
    )


def run_in_worker(method, args, context):
    workspace = WorkerWorkspace(method, args)
    try:
        result = _run_in_worker(method, args, context, workspace)
    except BaseException as exc:
        warnings = workspace.cleanup()
        if warnings and isinstance(exc, Exception):
            failure = type(exc) if isinstance(exc, (TaskCancelled, TimeoutError, _WorkerInterrupted)) else RuntimeError
            raise failure('。'.join([str(exc), *warnings])) from exc
        raise
    warnings = workspace.cleanup()
    if warnings:
        existing = result.get('warnings') or []
        result['warnings'] = (existing if isinstance(existing, list) else [existing]) + warnings
        result['msg'] = '。'.join([str(result.get('msg') or '处理结束'), *warnings])
    return result


def _run_in_worker(method, args, context, workspace):
    from pyapp.config.config import Config
    if context.cancel.is_set():
        raise TaskCancelled('任务已取消')
    regex_job = is_regex_replacement(method, args)
    command = [sys.executable]
    if not getattr(sys, 'frozen', False):
        command += ['-u', str(Path(__file__).resolve().parents[2] / 'main.py')]
    command += ['--operation-worker']
    kwargs = {'creationflags': subprocess.CREATE_NO_WINDOW} if sys.platform == 'win32' else {}
    process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                               text=True, encoding='utf-8', errors='replace', **kwargs)
    workspace.stopped = False
    events = queue.Queue()
    errors = deque(maxlen=12)
    channel = secrets.token_hex(16)

    def read_events():
        try:
            for line in process.stdout:
                try:
                    event = json.loads(line)
                except ValueError:
                    errors.append(line[-500:])
                    continue
                # Ignore incidental JSON written by a native library. Only this
                # worker may release a folder or report a publication.
                if isinstance(event, dict) and event.get('channel') == channel:
                    events.put(event)
        finally:
            events.put({'type': 'eof'})

    def read_errors():
        for line in process.stderr:
            errors.append(line[-500:])

    readers = [threading.Thread(target=read_events, daemon=True), threading.Thread(target=read_errors, daemon=True)]
    config = {name: str(getattr(Config, name, '')) for name in
              ('appDataDir', 'staticDir', 'codeDir', 'downloadDir', 'appSystem')}
    canceled_at = None
    temporary_paths = set()
    started = time.monotonic()
    dispatched = False
    try:
        for reader in readers:
            reader.start()
        request = {'method': method, 'args': args, 'config': config,
                   'workspaceProtocol': 1, 'channel': channel, 'temporaryRoot': workspace.default()}
        process.stdin.write(json.dumps(request, ensure_ascii=False) + '\n')
        process.stdin.flush()
        dispatched = True
        while True:
            workspace.observe(process)
            if context.cancel.is_set() and canceled_at is None:
                canceled_at = time.monotonic()
                try:
                    process.stdin.write('{"cancel":true}\n')
                    process.stdin.flush()
                except (BrokenPipeError, OSError):
                    pass
            if canceled_at and time.monotonic() - canceled_at > 2:
                raise TaskCancelled('已停止处理进程，已完成输出保留')
            elapsed = time.monotonic() - started
            if regex_job and not canceled_at and elapsed > 45:
                raise TimeoutError('正则替换超过 45 秒，已停止处理。请简化表达式或缩小文本范围')
            if elapsed > 7200:
                raise TimeoutError('处理超过两小时，已停止执行')
            try:
                event = events.get(timeout=0.1)
            except queue.Empty:
                continue
            if event.get('type') == 'staging':
                if canceled_at:
                    continue
                try:
                    control = {'staging': workspace.staging()}
                except (OSError, RuntimeError, ValueError) as exc:
                    control = {'stagingError': str(exc)}
                process.stdin.write(json.dumps(control) + '\n')
                process.stdin.flush()
            elif event.get('type') == 'progress':
                payload = event['payload']
                if payload.get('stagingReleased'):
                    workspace.release_staging()
                    continue
                if payload.get('workerProcess'):
                    workspace.process_event(process, payload['workerProcess'])
                    continue
                if payload.get('temporaryPath'):
                    temporary_paths.add(payload['temporaryPath'])
                if payload.get('temporaryRemoved'):
                    temporary_paths.discard(payload['temporaryRemoved'])
                asset = payload.get('outputAsset')
                if asset and not context.add_output(asset):
                    payload = {key: value for key, value in payload.items() if key != 'outputAsset'}
                context.emit(**payload)
            elif event.get('type') == 'result':
                return event['result']
            elif event.get('type') == 'eof':
                if context.cancel.is_set():
                    raise TaskCancelled('已取消处理')
                raise RuntimeError('处理进程异常退出：' + ''.join(errors)[-1500:])
    except Exception as exc:
        if not dispatched:
            raise
        # A cooperative stop sends its final result through the normal return
        # path. A lost channel or forced stop has no such publication boundary.
        if isinstance(exc, TaskCancelled):
            raise _WorkerStopped(str(exc)) from exc
        if isinstance(exc, TimeoutError):
            raise _WorkerTimeout(str(exc)) from exc
        raise _WorkerInterrupted(str(exc)) from exc
    finally:
        workspace.observe(process, force=True)
        workspace.finish(stop_process(process))
        for raw in temporary_paths:
            workspace.remove_temporary_file(raw)
        for stream in (process.stdin, process.stdout, process.stderr):
            with contextlib.suppress(OSError):
                stream.close()
        for reader in readers:
            if reader.ident is not None:
                reader.join(timeout=1)


def worker_main():
    # Windows GUI bundles intentionally set Python's standard streams to None.
    # Recover only the pipes explicitly supplied by our owning desktop process.
    if sys.platform == 'win32':
        import ctypes
        import msvcrt
        import os
        kernel = ctypes.WinDLL('kernel32', use_last_error=True)
        kernel.GetStdHandle.restype = ctypes.c_void_p
        kernel.GetStdHandle.argtypes = [ctypes.c_ulong]
        for name, number, mode, flag in [('stdin', -10, 'r', os.O_RDONLY), ('stdout', -11, 'w', os.O_WRONLY), ('stderr', -12, 'w', os.O_WRONLY)]:
            if getattr(sys, name) is None:
                handle = kernel.GetStdHandle(number & 0xffffffff)
                if not handle or handle == ctypes.c_void_p(-1).value:
                    raise RuntimeError('处理进程缺少宿主通信管道')
                stream = os.fdopen(msvcrt.open_osfhandle(handle, flag), mode, encoding='utf-8', buffering=1)
                setattr(sys, name, stream)
    # Pipes use the same UTF-8 protocol in source and frozen builds, regardless
    # of the host locale (Windows CI commonly defaults to cp1252).
    for name in ('stdin', 'stdout', 'stderr'):
        stream = getattr(sys, name)
        if hasattr(stream, 'reconfigure'):
            stream.reconfigure(encoding='utf-8', errors='replace')
    sink = sys.stdout
    request = json.loads(sys.stdin.readline())

    def send(kind, **data):
        if request.get('channel'):
            data['channel'] = request['channel']
        sink.write(json.dumps({'type': kind, **data}, ensure_ascii=False, default=str) + '\n')
        sink.flush()

    context = TaskContext(callback=lambda payload: send('progress', payload=payload))
    controls = queue.Queue()

    def read_controls():
        try:
            for line in sys.stdin:
                message = json.loads(line)
                if message.get('cancel'):
                    context.cancel.set()
                elif 'staging' in message or 'stagingError' in message:
                    controls.put(message)
        finally:
            if context.request_staging:
                # The desktop did not leave an orphan job authorized to write.
                context.cancel.set()

    def request_staging():
        checkpoint()
        send('staging')
        while True:
            checkpoint()
            try:
                reply = controls.get(timeout=0.1)
            except queue.Empty:
                continue
            if 'stagingError' in reply:
                raise ValueError(reply['stagingError'])
            return reply['staging']

    with contextlib.redirect_stdout(sys.stderr), task_context(context):
        previous_temp = tempfile.tempdir
        try:
            if request.get('workspaceProtocol') == 1:
                context.request_staging = request_staging
                if request.get('temporaryRoot'):
                    # This isolated process handles exactly one operation.
                    context.worker_temp = tempfile.tempdir = request['temporaryRoot']
            from pyapp.config.config import Config
            for name, value in request.get('config', {}).items():
                if name in {'appDataDir', 'staticDir', 'codeDir', 'downloadDir', 'appSystem'} and value:
                    setattr(Config, name, value)
            from api.api import API
            from api.operations import OPERATIONS, execute_operation
            method = request['method']
            # Literal replacements retain their in-process path. Only an active regex
            # needs isolation because Python's regular expression engine may block.
            if method not in OPERATIONS or not (method.startswith(ISOLATED_PREFIXES)
                                                or is_regex_replacement(method, request.get('args'))):
                raise ValueError('该操作不能在处理进程中执行')
            api = API()
            threading.Thread(target=read_controls, daemon=True).start()
            result = execute_operation(method, getattr(api, method), request.get('args', []))
        except Exception as exc:
            result = {'code': -1, 'msg': str(exc), 'errorCode': 'CANCELED' if context.cancel.is_set() else 'WORKER_FAILED'}
        finally:
            tempfile.tempdir = previous_temp
        result.setdefault('itemResults', context.item_results)
        result.setdefault('inputItems', context.input_items)
        merge_publications(result, context.outputs)
    send('result', result=result)
