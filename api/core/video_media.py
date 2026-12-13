"""Media metadata, time ranges and encoding budgets shared by video operations."""
from __future__ import annotations

import math
import re
import tempfile
import uuid
from contextlib import contextmanager
from fractions import Fraction
from pathlib import Path

from api.core.context import current_context
from api.core.file_rename import validate_leaf
from api.core.outputs import generated_name

VIDEO_FORMATS = frozenset({
    'mp4', 'mov', 'mkv', 'avi', 'webm', 'm4v', 'flv', 'ts', 'mts', 'm2ts',
    'mpeg', 'mpg', 'wmv', 'asf', '3gp', 'ogv', 'gif', 'mxf', 'vob', 'nut',
})
SAMPLE_RATES = (8000, 11025, 12000, 16000, 22050, 24000, 32000, 44100, 48000, 88200, 96000, 176400, 192000)


@contextmanager
def media_scratch(*, pass_log=False):
    """Track FFmpeg side files so the worker parent can clean up after forced cancellation."""
    prefix = f'.ppx-video.{uuid.uuid4().hex}.tmp'
    with tempfile.NamedTemporaryFile(prefix=prefix, suffix='.log' if pass_log else '.txt', delete=False) as handle:
        path = Path(handle.name)
    owned = [path]
    if pass_log:
        owned.extend(Path(str(path) + '-0.log' + extra) for extra in ('', '.temp', '.mbtree', '.mbtree.temp'))
    context = current_context()
    try:
        if context:
            for entry in owned:
                context.emit(temporaryPath=str(entry))
        yield path
    finally:
        for entry in owned:
            try:
                entry.unlink(missing_ok=True)
            except OSError:
                # Keep ownership registered for the parent to retry after stopping FFmpeg.
                continue
            if context:
                context.emit(temporaryRemoved=str(entry))


def integer(value, label, default=0, minimum=0, maximum=None):
    if value is None or value == '':
        return default
    try:
        number = float(value)
    except (TypeError, OverflowError, ValueError) as exc:
        raise ValueError(f'{label}必须为整数') from exc
    if isinstance(value, bool) or not number.is_integer() or number < minimum or (maximum is not None and number > maximum):
        limit = f'{minimum} 到 {maximum} 之间' if maximum is not None else f'不小于 {minimum}'
        raise ValueError(f'{label}必须为{limit}的整数')
    return int(number)


def positive_number(value):
    try:
        number = float(value)
    except (TypeError, OverflowError, ValueError):
        return 0.0
    return number if math.isfinite(number) and number > 0 and not isinstance(value, bool) else 0.0


def _stream_seconds(stream, ticks, seconds):
    """Use the stream's own time base. Negative PTS values are valid."""
    try:
        value = int(stream[ticks])
        scale = Fraction(stream['time_base'])
        if scale > 0 and value != -(1 << 63):
            return value * scale
    except (KeyError, TypeError, ValueError, ZeroDivisionError, OverflowError):
        pass
    try:
        return Fraction(str(stream.get(seconds)))
    except (ValueError, ZeroDivisionError):
        return None


def stream_duration(stream):
    return positive_number(_stream_seconds(stream, 'duration_ts', 'duration'))


def stream_offset(profile, stream):
    """Position in the same file-relative clock used by FFmpeg's input -ss."""
    position = _stream_seconds(stream, 'start_pts', 'start_time')
    if position is None:
        return 0.0
    base = _stream_seconds(profile.get('format', {}), 'start_pts', 'start_time')
    if base is None:
        starts = (_stream_seconds(item, 'start_pts', 'start_time') for item in profile.get('streams', [])
                  if item.get('codec_type') in ('video', 'audio') and not item.get('disposition', {}).get('attached_pic'))
        base = min((start for start in starts if start is not None), default=position)
    return float(position - base)


def stream_overlap(profile, stream, start=0.0, length=0.0):
    """None means the track end is unknown. Zero means the selection misses it."""
    offset = stream_offset(profile, stream)
    if length and offset >= start + length:
        return 0.0
    duration = stream_duration(stream)
    if not duration:
        return None
    end = min(start + length, offset + duration) if length else offset + duration
    return max(0.0, end - max(start, offset))


def duration_of(profile):
    duration = positive_number(profile.get('format', {}).get('duration'))
    if duration:
        return duration
    return max((stream_offset(profile, stream) + span for stream in profile.get('streams', [])
                if stream.get('codec_type') in ('video', 'audio') and (span := stream_duration(stream))), default=0.0)


def streams_of(profile, kind):
    return [stream for stream in profile.get('streams', [])
            if stream.get('codec_type') == kind and not stream.get('disposition', {}).get('attached_pic')]


def main_video(profile):
    videos = streams_of(profile, 'video')
    if not videos:
        raise ValueError('文件中没有可用的视频画面')
    return next((item for item in videos if item.get('disposition', {}).get('default')), videos[0])


def select_audio(profile, track=0, *, required=False):
    tracks = streams_of(profile, 'audio')
    if not tracks:
        if required or track:
            raise ValueError('文件中没有音轨')
        return None
    if track > len(tracks):
        raise ValueError(f'文件只有 {len(tracks)} 条音轨，请重新选择')
    if track:
        return tracks[track - 1]
    return next((item for item in tracks if item.get('disposition', {}).get('default')), tracks[0])


def rotation_of(video):
    angle = next((side['rotation'] for side in video.get('side_data_list', []) if 'rotation' in side),
                 video.get('tags', {}).get('rotate', 0))
    try:
        return int(float(angle)) % 360
    except (TypeError, ValueError, OverflowError):
        return 0


def screen_size(video):
    width, height = int(video['width']), int(video['height'])
    if rotation_of(video) in (90, 270):
        return height, width
    return width, height


def fit_size(video, max_width, max_height):
    """Square-pixel size for FFmpeg's auto-rotated input, including anamorphic clips."""
    width, height = screen_size(video)
    if min(width, height, max_width, max_height) < 2:
        raise ValueError('视频尺寸过小，无法进行缩放')
    try:
        sar = Fraction(str(video.get('sample_aspect_ratio')).replace(':', '/'))
        if sar <= 0:
            sar = Fraction(1)
    except (ValueError, ZeroDivisionError):
        sar = Fraction(1)
    if rotation_of(video) in (90, 270):
        sar = 1 / sar
    aspect = Fraction(width, height) * sar
    width_limit, height_limit = max_width // 2 * 2, max_height // 2 * 2
    if aspect >= Fraction(width_limit, height_limit):
        return width_limit, max(2, round(width_limit / aspect / 2) * 2)
    return max(2, round(height_limit * aspect / 2) * 2), height_limit


def frame_rate(video):
    for key in ('avg_frame_rate', 'r_frame_rate'):
        try:
            fps = Fraction(str(video.get(key)))
            if 0 < fps <= 1000:
                return str(fps)
        except (ValueError, ZeroDivisionError):
            pass
    return ''


def check_export(profile, expected, *, fast_copy=False, encoded_seconds=0.0):
    """Reject a truncated stream even if another track reaches the requested end."""
    for kind, requested in expected.items():
        label = '画面' if kind == 'video' else '音轨'
        streams = streams_of(profile, kind)
        if not streams or streams[0].get('nb_frames') in (0, '0'):
            raise RuntimeError(f'导出文件缺少有效的{label}，请检查所选时间范围')
        if not requested:
            continue  # no reliable reference duration for this input
        stream = streams[0]
        actual = stream_duration(stream)
        if not actual:
            actual = max(0.0, duration_of(profile) - max(0.0, stream_offset(profile, stream)))
        if profile.get('format', {}).get('format_name') == 'aac' and encoded_seconds:
            # Raw ADTS lacks a duration index. ffprobe estimates from bit rate.
            actual = encoded_seconds
        if not actual:
            continue
        margin = max(2.0 if fast_copy else 0.35, min(5.0, requested * 0.01))
        if kind == 'video' and (rate := frame_rate(stream)):
            margin = max(margin, float(2 / Fraction(rate)))
        if actual + margin < requested:
            raise RuntimeError(
                f'导出{label}时长不足，预计 {requested:.3f} 秒，实际 {actual:.3f} 秒。'
                '请检查源文件是否完整或调整选区'
            )


def profile_summary(profile):
    videos = streams_of(profile, 'video')
    video = main_video(profile) if videos else {}
    width, height = screen_size(video) if videos else (0, 0)
    return {
        'duration': duration_of(profile), 'width': width, 'height': height,
        'videoCodec': video.get('codec_name', ''), 'frameRate': frame_rate(video),
        'audioTracks': len(streams_of(profile, 'audio')),
    }


def seconds(value, label):
    """Accept seconds, M:SS or H:MM:SS with fractional seconds, rejecting bad ranges."""
    if value is None or value == '':
        return 0.0
    error = f'{label}请填写非负秒数或 时:分:秒.毫秒'
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        number = float(value)
    else:
        text = str(value).strip()
        if not re.fullmatch(r'(?:[0-9]+:){0,2}(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)', text):
            raise ValueError(error)
        parts = [float(part) for part in text.split(':')]
        if any(part >= 60 for part in parts[1:]):
            raise ValueError(f'{label}中的分、秒不能达到 60')
        number = sum(part * 60 ** index for index, part in enumerate(reversed(parts)))
    if not math.isfinite(number) or number < 0:
        raise ValueError(error)
    return number


def clip_bounds(options, duration):
    start = seconds(options.get('start'), '开始时间')
    end = seconds(options.get('end'), '结束时间')
    # The original workflow accepts zero as a sentinel for "to the end".
    if end and end <= start:
        raise ValueError('结束时间必须大于开始时间')
    if duration and (start >= duration or end > duration + 0.001):
        raise ValueError('截取范围超出视频时长')
    if duration and end:
        end = min(duration, end)
    return start, end, max(0.0, (end or duration) - start)


def time_arg(value):
    # Avoid scientific notation for very short fractions, and preserve sub-second cuts.
    return f'{value:.6f}'


def video_filter(max_height):
    if max_height == 1:
        raise ValueError('最大高度至少为 2 像素，保留原尺寸请设为 0')
    if max_height:
        return f"scale=-2:'trunc(min(ih,{max_height})/2)*2'"
    return 'pad=ceil(iw/2)*2:ceil(ih/2)*2'


def parse_bitrate(value):
    text = str(value if value not in (None, '') else '1500k').strip()
    match = re.fullmatch(r'([0-9]+(?:\.[0-9]*)?|\.[0-9]+)\s*([kKmMgG]?)(?:[bB](?:it)?(?:ps|/s)?)?', text)
    if match:
        bps = float(match[1]) * {'': 1, 'k': 1000, 'm': 1_000_000, 'g': 1_000_000_000}[match[2].lower()]
        if 1000 <= bps <= 2_000_000_000:
            return round(bps)
    raise ValueError('视频码率须在 1k 到 2G 之间，例如 1500k 或 2.5M')


def compression_plan(options, profile):
    mode = options.get('mode') or 'preset'
    duration = duration_of(profile)
    audio = None if options.get('mute') else select_audio(profile)
    audio_kbps = integer(options.get('audioBitrateKbps'), '音频码率', 128, 32, 320) if audio else 0
    height = integer(options.get('maxHeight'), '最大高度', maximum=8192)
    preset = str(options.get('ffPreset') or 'medium')
    video_args = ['-vf', video_filter(height), '-c:v', 'libx264', '-preset', preset, '-pix_fmt', 'yuv420p']
    target_bytes = video_bps = 0
    if mode == 'size':
        if not duration:
            raise ValueError('无法读取媒体时长，不能按目标体积计算码率')
        target_mb = options.get('targetSizeMB')
        target_mb = 20 if target_mb in (None, '') else positive_number(target_mb)
        if not target_mb or not math.isfinite(target_mb * 1_000_000):
            raise ValueError('目标体积必须是正数')
        # Decimal MB and kb/s. Reserve 2% for the container, then deduct the audio budget.
        target_bytes = round(target_mb * 1_000_000)
        video_bps = int(target_bytes * 8 * 0.98 / duration) - audio_kbps * 1000
        if video_bps < 64000:
            minimum = math.ceil((64 + audio_kbps) * duration / (8000 * 0.98) * 100) / 100
            raise ValueError(f'可用视频码率过低，请将目标提高至至少 {minimum:.2f} MB 或降低音频码率')
        if video_bps > 2_000_000_000:
            raise ValueError('按照当前时长计算的码率过高，请减小目标体积或选择质量预设')
        video_args += ['-b:v', str(video_bps)]
    elif mode == 'bitrate':
        video_bps = parse_bitrate(options.get('bitrate'))
        video_args += ['-b:v', str(video_bps), '-bufsize', str(video_bps), '-maxrate', str(video_bps)]
    elif mode == 'preset':
        crf = {'high': 20, 'balanced': 24, 'small': 30}.get(str(options.get('preset') or 'balanced').lower(), 24)
        video_args += ['-crf', str(crf)]
    else:
        raise ValueError('请选择质量预设、视频码率或目标体积')
    audio_args = ['-map', f"0:{audio['index']}", '-c:a', 'aac', '-b:a', f'{audio_kbps}k'] if audio else ['-an']
    return video_args, audio_args, {
        'targetBytes': target_bytes, 'videoBitrate': video_bps, 'audioBitrateKbps': audio_kbps,
        'passes': 2 if mode == 'size' else 1, 'maxHeight': height,
    }


def audio_encoding(options):
    extension = str(options.get('audioFormat') or 'mp3').lower().lstrip('.')
    codec = {'mp3': 'libmp3lame', 'aac': 'aac', 'm4a': 'aac', 'wav': 'pcm_s16le', 'flac': 'flac'}.get(extension)
    if not codec:
        raise ValueError('请选择 MP3、AAC、M4A、WAV 或 FLAC 格式')
    channels = integer(options.get('channels'), '声道数', maximum=2)
    rate = integer(options.get('sampleRate'), '采样率', maximum=192000)
    max_rate = {'mp3': 48000, 'aac': 96000, 'm4a': 96000}.get(extension, 192000)
    if rate and (rate not in SAMPLE_RATES or rate > max_rate):
        raise ValueError(f'{extension.upper()} 不支持所选采样率，请选择其他采样率或自动')
    args = ['-c:a', codec]
    if extension in {'mp3', 'aac', 'm4a'}:
        bitrate = {'high': '320k', 'medium': '192k', 'low': '128k'}.get(options.get('quality'), '192k')
        args += ['-b:a', bitrate]
    if channels:
        args += ['-ac', str(channels)]
    if rate:
        args += ['-ar', str(rate)]
    return extension, args


def media_output(source: Path, options, suffix, extension):
    extension = str(extension).lstrip('.').lower()
    if extension not in VIDEO_FORMATS | {'mp3', 'flac', 'wav', 'm4a', 'aac'}:
        raise ValueError('请选择支持的单文件媒体格式')
    name = str(options.get('outputName') or generated_name(source.stem, f'_{suffix}', '.' + extension)).strip()
    if not name or name in {'.', '..'} or re.search(r'[<>:"/\\|?*\x00-\x1f]', name):
        raise ValueError('输出名称中不能包含路径或非法字符')
    if not name.lower().endswith('.' + extension):
        name += '.' + extension
    directory = Path(options.get('outputDir') or source.parent / suffix).expanduser()
    return directory / validate_leaf(name)
