"""Cooperative cancellation, measurable progress and owned child processes."""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import threading
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from pathlib import Path


class TaskCancelled(Exception):
    pass


@dataclass
class TaskContext:
    cancel: threading.Event = field(default_factory=threading.Event)
    callback: object = None
    outputs: list = field(default_factory=list)
    input_items: list = field(default_factory=list)
    item_results: list = field(default_factory=list)
    input_moment: str | None = None
    request_staging: object = None
    worker_temp: str | None = None
    _output_paths: set = field(default_factory=set, init=False, repr=False)

    def add_output(self, asset):
        if len(self._output_paths) != len(self.outputs):
            self._output_paths = {item['path'] for item in self.outputs}
        path = asset['path']
        if path in self._output_paths:
            return False
        self._output_paths.add(path)
        self.outputs.append(asset)
        return True

    def emit(self, **payload):
        if 'inputItems' in payload:
            self.input_items = payload['inputItems']
            self.input_moment = payload.get('inputMoment')
        if payload.get('itemResult'):
            self.item_results.append(payload['itemResult'])
        if isinstance(payload.get('itemResults'), list):
            self.item_results = payload['itemResults']
        if self.callback:
            self.callback(payload)


_current = ContextVar('ppx_task_context', default=None)


@contextmanager
def task_context(context):
    token = _current.set(context)
    try:
        yield context
    finally:
        _current.reset(token)


def current_context():
    return _current.get()


@contextmanager
def operation_directory(*, prefix, dir=None):
    """Use the parent's private workspace inside a worker. Direct calls stay local."""
    context = current_context()
    if not context or not context.request_staging:
        with tempfile.TemporaryDirectory(prefix=prefix, dir=dir) as directory:
            yield directory
        return
    workspace = Path(context.request_staging())
    try:
        if dir is not None and workspace.parent.parent != Path(dir).resolve(strict=True):
            raise ValueError('输出目录已变化，请重新选择后再处理')
        yield str(workspace)
    finally:
        # No path crosses this boundary. The desktop knows which folder was lent.
        context.emit(stagingReleased=True)


def record_inputs(paths, *, moment=None):
    context = _current.get()
    if context:
        fields = {'inputMoment': moment} if moment else {}
        context.emit(inputItems=[str(path) for path in paths], **fields)


def record_item(path, status, message='', outputs=None, *, source_signature=None):
    context = _current.get()
    if context:
        fields = {'sourceSignature': source_signature} if source_signature else {}
        context.emit(itemResult={'input': str(path), 'status': status, 'message': message, 'outputs': outputs or [],
                                'errorCode': 'OPERATION_FAILED' if status == 'failed' else None, **fields})


def checkpoint():
    context = _current.get()
    if context and context.cancel.is_set():
        raise TaskCancelled('任务已取消')


def report_progress(current=0, total=0, message='正在处理'):
    checkpoint()
    context = _current.get()
    if context:
        context.emit(current=current, total=total, message=message,
                     progress=min(99, round(current * 100 / total)) if total else None)


def iter_progress(items, message='正在处理'):
    total = len(items) if hasattr(items, '__len__') else 0
    report_progress(0, total, message)
    for index, item in enumerate(items, 1):
        checkpoint()
        yield item
        report_progress(index, total, message)


def publish_output(path):
    from api.core.outputs import output_asset
    context = _current.get()
    if context:
        asset = output_asset(path)
        if context.add_output(asset):
            context.emit(outputAsset=asset)


def stop_process(process):
    """Return whether the worker and all observed descendants have exited."""
    if process.poll() is not None:
        return True
    verified = False
    children = []
    try:
        import psutil
        parent = psutil.Process(process.pid)
        if process.poll() is not None:
            return True
        children = parent.children(recursive=True)
        for child in reversed(children):
            try:
                child.terminate()
            except psutil.Error:
                pass
        parent.terminate()
        _, alive = psutil.wait_procs([*children, parent], timeout=1)
        for child in alive:
            try:
                child.kill()
            except psutil.Error:
                pass
        if alive:
            _, alive = psutil.wait_procs(alive, timeout=1)
        verified = not alive
    except Exception:
        if process.poll() is None:
            process.kill()
        elif not children:
            # The process can exit between poll() and psutil.Process().
            verified = True
    process.wait(timeout=5)
    return verified


def _process_event(state):
    context = current_context()
    if context and context.request_staging:
        # Never ask the desktop to kill or inspect a PID from a message.
        context.emit(workerProcess=state)


def launch_task_process(*args, **kwargs):
    """Launch an external tool, without changing the desktop or worker environment."""
    context = current_context()
    scratch = context.worker_temp if context else ''
    bundle = getattr(sys, '_MEIPASS', '') if sys.platform.startswith('linux') else ''
    if scratch or bundle:
        original = kwargs.get('env')
        environment = dict(original if original is not None else os.environ)
        if scratch:
            # Node, LibreOffice and FFmpeg choose temporary paths independently.
            environment.update(TEMP=scratch, TMP=scratch, TMPDIR=scratch)
        if bundle:
            # PyInstaller prepends its own libraries. A system executable needs
            # the library path it would have seen before the desktop started.
            command = args[0] if args else kwargs.get('args')
            program = command[0] if isinstance(command, (tuple, list)) else command
            bundled = program and Path(os.fsdecode(program)).is_relative_to(bundle)
            if not bundled:
                previous = environment.get('LD_LIBRARY_PATH_ORIG')
                if previous is None:
                    environment.pop('LD_LIBRARY_PATH', None)
                else:
                    environment['LD_LIBRARY_PATH'] = previous
        kwargs['env'] = environment
    process = subprocess.Popen(*args, **kwargs)
    try:
        _process_event('started')
    except Exception:
        stop_process(process)
        raise
    return process


def finish_task_process(process):
    stopped = False
    try:
        stopped = stop_process(process)
    finally:
        _process_event('stopped' if stopped else 'uncertain')


def run_process(args, *, timeout=300, text=True, input=None, check=False, **kwargs):
    """subprocess.run equivalent with cancellation and a bounded execution time."""
    import time
    checkpoint()
    kwargs.pop('capture_output', None)
    if sys.platform == 'win32':
        kwargs.setdefault('creationflags', subprocess.CREATE_NO_WINDOW)
    process = launch_task_process(args, stdin=subprocess.PIPE if input is not None else subprocess.DEVNULL,
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=text, **kwargs)
    started = time.monotonic()
    first = True
    try:
        while True:
            checkpoint()
            if time.monotonic() - started > timeout:
                raise subprocess.TimeoutExpired(args, timeout)
            try:
                stdout, stderr = process.communicate(input=input if first else None, timeout=0.15)
                break
            except subprocess.TimeoutExpired:
                first = False
        result = subprocess.CompletedProcess(args, process.returncode, stdout, stderr)
        if check:
            result.check_returncode()
        return result
    finally:
        finish_task_process(process)
