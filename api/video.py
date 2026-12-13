#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""本地视频预览、处理与导出。"""
from __future__ import annotations

import base64
import json
import mimetypes
import shutil
import tempfile
from pathlib import Path
from typing import Dict

from api.core.context import checkpoint, run_process
from api.core.outputs import atomic_output
from api.core.video_concat import concat_report, copied_spans, copy_args, transcode_args
from api.core.video_encoder import available_encoders, encode
from api.core.video_media import (
    VIDEO_FORMATS,
    audio_encoding,
    check_export,
    clip_bounds,
    compression_plan,
    duration_of,
    fit_size,
    integer,
    main_video,
    media_output,
    positive_number,
    profile_summary,
    screen_size,
    seconds,
    select_audio,
    stream_duration,
    stream_overlap,
    streams_of,
    time_arg,
    video_filter,
)
from api.core.video_runtime import find_video_program
from api.utils import api_error, api_success, ensure_file_path, ensure_files_payload


class VideoTool:
    """视频工具"""

    def _validate(self, options: Dict | None) -> Dict:
        if options is None:
            return {}
        if not isinstance(options, dict):
            raise ValueError('参数格式错误')
        return options

    def _require_ffmpeg(self) -> str:
        ffmpeg = find_video_program('ffmpeg', shutil.which)
        if not ffmpeg:
            raise OSError('未检测到 FFmpeg，请先安装或在系统 PATH 中配置')
        return ffmpeg

    def _require_ffprobe(self) -> str:
        ffprobe = find_video_program('ffprobe', shutil.which)
        if not ffprobe:
            raise OSError('未检测到 ffprobe，请安装完整 FFmpeg')
        return ffprobe

    def video_checkEnvironment(self):
        """启动操作前检查 FFmpeg 工具链，供界面给出可执行的安装提示。"""
        ffmpeg = find_video_program('ffmpeg', shutil.which)
        ffprobe = find_video_program('ffprobe', shutil.which)
        if not ffmpeg or not ffprobe:
            missing = [name for name, path in (('ffmpeg', ffmpeg), ('ffprobe', ffprobe)) if not path]
            return api_error(f'视频功能缺少运行环境：{", ".join(missing)}', available=False, missing=missing)
        return api_success('FFmpeg 环境已就绪', available=True, ffmpegPath=ffmpeg, ffprobePath=ffprobe)

    def _inspect(self, source, *, exported=False):
        result = run_process([
            self._require_ffprobe(), '-v', 'error', '-protocol_whitelist', 'file',
            '-show_format', '-show_streams', '-show_data_hash', 'sha256', '-of', 'json', str(source.absolute()),
        ], text=True, encoding='utf-8', errors='replace', timeout=30)
        if result.returncode or (exported and result.stderr.strip()):
            raise ValueError(result.stderr.strip() or '无法读取媒体信息')
        return json.loads(result.stdout)

    def _run(self, args, destination, duration, *, video=True, audio=False, analysis_args=None,
             expected=None, fast_copy=False):
        required = {}
        for kind, enabled in (('video', video), ('audio', audio)):
            if enabled:
                required[kind] = (expected or {}).get(kind, duration or None)
        if required.get('video') == 0:
            raise ValueError('所选片段没有画面，请调整时间范围')
        if required.get('audio') == 0:
            raise ValueError('所选片段没有音频数据，请调整音轨或时间范围')
        # Optional sound in a picture preview may legitimately be absent.
        abort = 'empty_output_stream' if audio else 'empty_output'
        args = [args[0], '-abort_on', abort, *args[1:]]
        with atomic_output(destination) as (temporary, final):
            elapsed = encode(args, temporary, duration, analysis_args=analysis_args)
            checked = self._inspect(temporary, exported=True)
            check_export(checked, required, fast_copy=fast_copy, encoded_seconds=elapsed)
            checkpoint()
        return final, checked

    def video_inspect(self, options=None):
        try:
            source = ensure_file_path(self._validate(options).get('filePath'))
            info = self._inspect(source)
            return api_success(
                '媒体检查完成', streams=info.get('streams', []), format=info.get('format', {}),
                summary=profile_summary(info), encoders=sorted(available_encoders(self._require_ffmpeg())),
            )
        except Exception as exc:
            return api_error(f'媒体检查失败：{exc}', errorCode='MEDIA_INSPECTION_FAILED')

    def video_preview(self, options: Dict | None = None):
        """小文件可直接预览，转码片段的时长与原始媒体时长分别返回。"""
        try:
            opts = self._validate(options)
            source = ensure_file_path(opts.get('filePath') or opts.get('file') or opts.get('path')).absolute()
            info = self._inspect(source)
            video = main_video(info)
            track = integer(opts.get('audioTrack'), '音轨编号')
            require_audio = bool(opts.get('requireAudio') or track)
            audio = select_audio(info, track, required=require_audio)
            max_bytes = int(positive_number(opts.get('maxBytes')) or 16 * 1024 * 1024)
            max_bytes = max(1024 * 1024, min(max_bytes, 64 * 1024 * 1024))
            duration = duration_of(info)
            start = seconds(opts.get('start'), '预览起点')
            if duration and start >= duration:
                raise ValueError('预览起点超出视频时长')
            length = max(0.001, min(30.0, positive_number(opts.get('duration')) or 15.0))
            if duration:
                length = min(length, duration - start)
            segment = (opts.get('start') is not None or require_audio
                       or source.stat().st_size > max_bytes or source.suffix.lower() not in {'.mp4', '.webm'})
            if segment:
                width, height = screen_size(video)
                preview_width, preview_height = fit_size(video, min(960, width), min(960, height))
                args = [
                    self._require_ffmpeg(), '-y', '-ss', time_arg(start), '-i', str(source), '-t', time_arg(length),
                    '-map', f"0:{video['index']}", '-vf', f'scale={preview_width}:{preview_height},setsar=1',
                    '-c:v', 'libx264', '-preset', 'ultrafast', '-crf', '28', '-pix_fmt', 'yuv420p',
                    '-maxrate', '2400k', '-bufsize', '4800k', '-movflags', '+faststart',
                ]
                expected = {'video': stream_overlap(info, video, start, length),
                            'audio': stream_overlap(info, audio, start, length) if audio else None}
                if audio and expected['audio'] != 0:
                    args += ['-map', f"0:{audio['index']}", '-c:a', 'aac', '-ac', '2', '-b:a', '96k']
                with tempfile.TemporaryDirectory(prefix='ppx-video-preview-') as temp:
                    preview, checked = self._run(
                        args, Path(temp) / 'preview.mp4', length, audio=require_audio, expected=expected,
                    )
                    if preview.stat().st_size > max_bytes:
                        raise ValueError('预览数据过大，请缩短预览长度')
                    data = preview.read_bytes()
                    length = min(length, duration_of(checked) or length)
                mime = 'video/mp4'
            else:
                data = source.read_bytes()
                mime = mimetypes.guess_type(source.name)[0] or 'video/mp4'
                length = duration
            return api_success(
                '片段预览已生成' if segment else '视频预览生成成功',
                preview=f'data:{mime};base64,' + base64.b64encode(data).decode('ascii'),
                size=len(data), duration=duration, previewStart=start, previewDuration=length, segment=segment,
            )
        except Exception as exc:
            return api_error(f'视频预览失败：{exc}')

    def video_format_convert(self, options: Dict | None = None):
        """兼容既有视频格式转换工作流。"""
        try:
            opts = self._validate(options)
            source = ensure_file_path(opts.get('filePath')).absolute()
            info = self._inspect(source)
            target = str(opts.get('targetFormat') or 'mp4').lstrip('.').lower()
            quality = str(opts.get('qualityPreset') or 'medium').lower()
            dest = media_output(source, opts, 'convert', target)
            args = [self._require_ffmpeg(), '-y', '-i', str(source)]
            copy = quality in {'origin', 'original', 'source', 'copy'}
            if copy:
                args += ['-c', 'copy']
            else:
                crf = {'high': 18, 'medium': 22, 'low': 28}.get(quality, 22)
                vcodec = opts.get('videoCodec') or ('libvpx-vp9' if target == 'webm' else 'libx264')
                acodec = opts.get('audioCodec') or ('libopus' if target == 'webm' else 'aac')
                if target == 'webm' and (vcodec not in {'libvpx', 'libvpx-vp9', 'libaom-av1', 'libsvtav1'}
                                         or acodec not in {'libopus', 'libvorbis'}):
                    raise ValueError('WebM 需要 VP8/VP9/AV1 视频及 Opus/Vorbis 音频，请调整编码器')
                args += ['-c:v', vcodec, '-crf', str(crf), '-c:a', acodec]
                if vcodec in {'libx264', 'libx265'}:
                    args += ['-preset', str(opts.get('preset') or 'medium')]
            is_audio = target not in VIDEO_FORMATS
            kind = 'audio' if is_audio else 'video'
            candidates = streams_of(info, kind)
            reference = stream_duration(candidates[0]) if len(candidates) == 1 else None
            dest, _ = self._run(args, dest, duration_of(info), video=not is_audio, audio=is_audio,
                                expected={kind: reference or None}, fast_copy=copy)
            return api_success('格式转换完成', file=str(dest))
        except Exception as exc:
            return api_error(f'格式转换失败：{exc}')

    def video_compress(self, options: Dict | None = None):
        try:
            opts = self._validate(options)
            source = ensure_file_path(opts.get('filePath')).absolute()
            source_bytes = source.stat().st_size
            info = self._inspect(source)
            video = main_video(info)
            video_args, audio_args, plan = compression_plan(opts, info)
            audio = select_audio(info) if plan['audioBitrateKbps'] else None
            dest = media_output(source, opts, 'compress', 'mp4')
            common = [self._require_ffmpeg(), '-y', '-i', str(source), '-map', f"0:{video['index']}", *video_args]
            dest, checked = self._run(
                [*common, *audio_args, '-movflags', '+faststart'], dest, duration_of(info),
                audio=bool(audio), analysis_args=common if plan['passes'] == 2 else None,
                expected={'video': stream_duration(video) or None,
                          'audio': (stream_duration(audio) or None) if audio else None},
            )
            output_bytes = dest.stat().st_size
            return api_success(
                '压缩完成', file=str(dest), sourceBytes=source_bytes, outputBytes=output_bytes,
                summary=profile_summary(checked), **plan,
            )
        except Exception as exc:
            return api_error(f'压缩失败：{exc}')

    def video_cut(self, options: Dict | None = None):
        try:
            opts = self._validate(options)
            source = ensure_file_path(opts.get('filePath')).absolute()
            info = self._inspect(source)
            video, audio = main_video(info), select_audio(info)
            start, end, length = clip_bounds(opts, duration_of(info))
            expected = {'video': stream_overlap(info, video, start, length),
                        'audio': stream_overlap(info, audio, start, length) if audio else None}
            if expected['audio'] == 0:
                audio = None
            copy = bool(opts.get('fastCopy'))
            dest = media_output(source, opts, 'clip', source.suffix if copy else 'mp4')
            args = [self._require_ffmpeg(), '-y', '-ss', time_arg(start), '-i', str(source),
                    '-map', f"0:{video['index']}"]
            if audio:
                args += ['-map', f"0:{audio['index']}"]
            if end:
                args += ['-t', time_arg(length)]
            if copy:
                args += ['-c', 'copy']
            else:
                args += ['-vf', video_filter(0), '-c:v', 'libx264', '-preset', 'medium', '-crf', '20',
                         '-pix_fmt', 'yuv420p', '-movflags', '+faststart']
                if audio:
                    args += ['-c:a', 'aac']
            dest, checked = self._run(args, dest, length, audio=bool(audio), expected=expected, fast_copy=copy)
            return api_success(
                '截取完成', file=str(dest), outputBytes=dest.stat().st_size, fastCopy=copy,
                requestedDuration=length, summary=profile_summary(checked),
            )
        except Exception as exc:
            return api_error(f'截取失败：{exc}')

    def video_extract_audio(self, options: Dict | None = None):
        try:
            opts = self._validate(options)
            source = ensure_file_path(opts.get('filePath')).absolute()
            info = self._inspect(source)
            track = integer(opts.get('audioTrack'), '音轨编号')
            audio = select_audio(info, track, required=True)
            start, end, length = clip_bounds(opts, duration_of(info))
            extension, codec = audio_encoding(opts)
            dest = media_output(source, opts, 'audio', extension)
            args = [self._require_ffmpeg(), '-y', '-ss', time_arg(start), '-i', str(source),
                    '-map', f"0:{audio['index']}", '-vn']
            if end:
                args += ['-t', time_arg(length)]
            dest, checked = self._run(
                [*args, *codec], dest, length, video=False, audio=True,
                expected={'audio': stream_overlap(info, audio, start, length)},
            )
            exported = select_audio(checked, required=True)
            return api_success(
                '音频提取完成', file=str(dest), outputBytes=dest.stat().st_size, requestedDuration=length,
                summary=profile_summary(checked), audioCodec=exported.get('codec_name'),
                channels=exported.get('channels'), sampleRate=exported.get('sample_rate'),
            )
        except Exception as exc:
            return api_error(f'音频提取失败：{exc}')

    def _concat_sources(self, options):
        raw = options.get('files') or options.get('fileList')
        if not raw:
            raise ValueError('请至少选择 2 个视频文件')
        files = ensure_files_payload({'files': raw})
        if len(files) < 2:
            raise ValueError('请至少选择 2 个视频文件')
        target = str(options.get('targetFormat') or files[0].suffix or 'mp4').lstrip('.').lower()
        if target not in VIDEO_FORMATS:
            raise ValueError('请选择支持的视频输出格式')
        profiles = []
        for index, path in enumerate(files, start=1):
            checkpoint()
            try:
                info = self._inspect(path)
                main_video(info)
                profiles.append(info)
            except ValueError as exc:
                raise ValueError(f'第 {index} 项「{path.name}」无法拼接，{exc}') from exc
        return files, profiles, target, concat_report(files, profiles, target)

    def video_concat_preview(self, options=None):
        try:
            _, _, _, report = self._concat_sources(self._validate(options))
            message = '媒体参数匹配，可尝试直接拼接' if report['compatible'] else '部分素材参数不兼容，请使用重新编码'
            return api_success(message, **report)
        except Exception as exc:
            return api_error(f'拼接检查失败：{exc}')

    def video_concat(self, options: Dict | None = None):
        try:
            opts = self._validate(options)
            files, profiles, target, report = self._concat_sources(opts)
            ffmpeg = self._require_ffmpeg()
            dest = media_output(files[0], opts, 'concat', target)
            reencode = bool(opts.get('reencode'))
            if reencode:
                args = transcode_args(ffmpeg, files, profiles, target, opts)
                dest, checked = self._run(args, dest, report['reencodeDuration'], audio=report['withAudio'])
            else:
                for index, row in enumerate(report['files'], start=1):
                    if row['differences']:
                        reason = '、'.join(row['differences'])
                        raise ValueError(f'第 {index} 项不兼容（{reason}），请开启重新编码拼接')
                with copy_args(ffmpeg, files, profiles[0]) as args:
                    dest, checked = self._run(
                        args, dest, report['totalDuration'], audio=report['withAudio'],
                        expected=copied_spans(profiles, report['totalDuration']), fast_copy=True,
                    )
            return api_success(
                '视频合成完成', file=str(dest), outputBytes=dest.stat().st_size, summary=profile_summary(checked),
                reencode=reencode, sourceCount=len(files),
            )
        except Exception as exc:
            return api_error(f'视频合成失败：{exc}')
