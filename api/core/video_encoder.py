"""Run FFmpeg without opening a terminal, with progress and cancellation for both passes."""
from __future__ import annotations

import os
import queue
import subprocess
import threading
import time
from collections import deque

from api.core.context import checkpoint, finish_task_process, launch_task_process, report_progress, run_process
from api.core.video_media import media_scratch


def available_encoders(ffmpeg):
    result = run_process([ffmpeg, '-hide_banner', '-encoders'], text=True,
                         encoding='utf-8', errors='replace', timeout=15)
    if result.returncode:
        raise ValueError('读取 FFmpeg 编码器列表失败')
    encoders = set()
    for line in result.stdout.splitlines():
        fields = line.split()
        if len(fields) >= 2 and fields[0][:1] in {'V', 'A'} and fields[1] != '=':
            encoders.add(fields[1])
    return encoders


def _command(args):
    # The default error-rate threshold lets FFmpeg exit successfully after
    # decoding a partially damaged source. Apply strict errors to both passes.
    command = [args[0], '-hide_banner', '-loglevel', 'error', '-xerror', '-nostdin', '-progress', 'pipe:1', '-nostats']
    for value in args[1:]:
        if value == '-i':
            # Local media and our temporary concat list only. Never follow network playlists.
            command.extend(['-protocol_whitelist', 'file'])
        command.append(value)
    return command


def _pass(args, duration, *, number=1, passes=1):
    checkpoint()
    lines = queue.SimpleQueue()
    errors = deque(maxlen=12)
    encoded_seconds = 0.0
    process = launch_task_process(
        _command(args), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        text=True, encoding='utf-8', errors='replace', creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
    )

    def read_progress():
        nonlocal encoded_seconds
        for line in process.stdout:
            if line.startswith('out_time_us='):
                try:
                    encoded_seconds = max(0.0, int(line.partition('=')[2]) / 1_000_000)
                except ValueError:
                    continue  # e.g. N/A before the first packet
                lines.put(encoded_seconds)

    def read_errors():
        for line in process.stderr:
            errors.append(line.rstrip())

    readers = [threading.Thread(target=target, daemon=True) for target in (read_progress, read_errors)]
    started = time.monotonic()
    try:
        for reader in readers:
            reader.start()
        stage = ('分析画面' if number == 1 else '编码输出') if passes == 2 else '正在处理'
        report_progress((number - 1) * duration, passes * duration, stage)
        while process.poll() is None or not lines.empty():
            checkpoint()
            if time.monotonic() - started > 7200:
                raise TimeoutError('单次视频处理超过两小时，请分段处理')
            try:
                elapsed = lines.get(timeout=0.1)
            except queue.Empty:
                continue
            message = f'{stage} {elapsed:.1f} 秒' + (f' / {duration:.1f} 秒' if duration else '')
            completed = (number - 1) * duration + (min(duration, elapsed) if duration else elapsed)
            report_progress(completed, passes * duration, message)
    finally:
        finish_task_process(process)
        for reader in readers:
            if reader.ident is not None:
                reader.join(timeout=1)
        process.stdout.close()
        process.stderr.close()
    if process.returncode:
        details = '\n'.join(errors)
        if 'empty' in details.lower() and 'stream' in details.lower():
            raise RuntimeError('所选片段缺少画面或音频数据，请检查音轨和时间范围')
        raise RuntimeError(details or 'FFmpeg 执行失败')
    checkpoint()
    return encoded_seconds


def encode(args, destination, duration, *, analysis_args=None):
    """The caller owns the temporary destination and publishes only after inspection."""
    requested = {args[index + 1] for index, flag in enumerate(args[:-1]) if flag in ('-c:v', '-c:a')} - {'copy'}
    if requested:
        missing = requested - available_encoders(args[0])
        if missing:
            raise ValueError('当前 FFmpeg 缺少编码器：' + ', '.join(sorted(missing)))
    if analysis_args is None:
        return _pass([*args, str(destination)], duration)
    # Keep concurrent x264 runs on separate log prefixes.
    with media_scratch(pass_log=True) as prefix:
        log = ['-passlogfile', str(prefix)]
        _pass([*analysis_args, '-pass', '1', *log, '-an', '-f', 'null', os.devnull], duration, passes=2)
        return _pass([*args, '-pass', '2', *log, str(destination)], duration, number=2, passes=2)
