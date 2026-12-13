"""Inspect concat compatibility and build an explicit, ordered audio/video graph."""
from __future__ import annotations

from contextlib import contextmanager
from fractions import Fraction
from math import floor

from api.core.video_media import (
    duration_of,
    fit_size,
    frame_rate,
    integer,
    main_video,
    media_scratch,
    profile_summary,
    rotation_of,
    screen_size,
    select_audio,
    stream_duration,
    stream_offset,
)

_SAMPLE_RATE = 48000


def _picture_duration(profile, video, fps):
    # concat uses the *longest* stream in each segment. An earlier audio start or
    # a trailing audio-only section must not move every following picture.
    duration = stream_duration(video)
    if not duration and (total := duration_of(profile)):
        duration = max(0.0, total - stream_offset(profile, video))
    if not duration:
        return 0.0
    frames = max(1, floor(duration * fps + 0.5))  # fps filter, round=near
    return float(frames / fps)


def _audio_offset(profile, video, track):
    return stream_offset(profile, track) - stream_offset(profile, video) if track else None


def _audio_filter(index, track, offset, duration):
    """Align each 48 kHz stereo segment to the first selected picture."""
    count = max(1, round(duration * _SAMPLE_RATE))
    shift = round((offset or 0.0) * _SAMPLE_RATE)
    span = stream_duration(track) if track else 0
    if not track or shift >= count or (span and shift + round(span * _SAMPLE_RATE) <= 0):
        source = f'anullsrc=r={_SAMPLE_RATE}:cl=stereo'
    else:
        source = (
            f"[{index}:{track['index']}]asetpts=PTS-STARTPTS,"
            f'aresample={_SAMPLE_RATE}:async=1:first_pts=0,aformat=channel_layouts=stereo'
        )
        if shift > 0:
            source += f',adelay=delays={shift}S:all=1'
        elif shift < 0:
            source += f',atrim=start_sample={-shift}'
        source += f',apad=whole_len={count}'
    # atrim leaves the original timestamps intact. Rebuild them from sample
    # counts after filling gaps and trimming, so every concat input starts at 0.
    return f'{source},atrim=end_sample={count},asetpts=N/SR/TB[a{index}]'


def _differences(first, profile):
    base = first['streams']
    current = profile['streams']
    if [stream['codec_type'] for stream in base] != [stream['codec_type'] for stream in current]:
        return ['媒体流数量或顺序']
    details = []
    properties = (
        ('编码', ('codec_name', 'profile')),
        ('尺寸', ('width', 'height', 'sample_aspect_ratio')),
        ('像素格式', ('pix_fmt',)),
        ('帧率', ('r_frame_rate',)),
        ('时间基准', ('time_base',)),
        ('音轨', ('sample_rate', 'channels', 'channel_layout')),
        ('编码配置', ('extradata_hash',)),
    )
    for original, source in zip(base, current, strict=True):
        for label, keys in properties:
            if any(original.get(key) != source.get(key) for key in keys):
                details.append(label)
        if original.get('codec_type') == 'video' and rotation_of(original) != rotation_of(source):
            details.append('旋转方向')
        if any(original.get('disposition', {}).get(key) != source.get('disposition', {}).get(key)
               for key in ('default', 'attached_pic')):
            details.append('默认轨道或封面')
    return list(dict.fromkeys(details))


def concat_report(files, profiles, target):
    rows, total = [], 0.0
    fps = Fraction(frame_rate(main_video(profiles[0])) or '30')
    reencoded = 0.0
    known = picture_known = True
    for index, (path, profile) in enumerate(zip(files, profiles, strict=True)):
        video = main_video(profile)
        audio = select_audio(profile)
        summary = profile_summary(profile)
        picture_duration = _picture_duration(profile, video, fps)
        issues = _differences(profiles[0], profile) if index else []
        if target == 'webm' and (video.get('codec_name') not in {'vp8', 'vp9', 'av1'}
                                 or (audio and audio.get('codec_name') not in {'opus', 'vorbis'})):
            issues.append('WebM 不支持当前编码')
        if target == 'mp4' and video.get('codec_name') in {'prores', 'dnxhd'}:
            issues.append('MP4 不支持当前视频编码')
        rows.append({
            'path': str(path), 'streams': profile['streams'], 'summary': summary, 'differences': issues,
            'offset': total if known else None,
            'reencodeOffset': reencoded if picture_known else None,
            'reencodeDuration': picture_duration, 'audioOffset': _audio_offset(profile, video, audio),
        })
        total += summary['duration']
        reencoded += picture_duration
        known = known and summary['duration'] > 0
        picture_known = picture_known and picture_duration > 0
    return {
        'files': rows, 'compatible': not any(row['differences'] for row in rows),
        'totalDuration': total if known else 0, 'withAudio': any(row['summary']['audioTracks'] for row in rows),
        'reencodeDuration': reencoded if picture_known else 0,
    }


def copied_spans(profiles, total):
    """The concat demuxer advances by file duration, including track gaps."""
    first, last = profiles[0], profiles[-1]
    spans = {}
    for kind, select in (('video', main_video), ('audio', select_audio)):
        start, end = select(first), select(last)
        if not total or not start or not end or not stream_duration(end):
            spans[kind] = None
            continue
        last_end = total - duration_of(last) + stream_offset(last, end) + stream_duration(end)
        spans[kind] = max(0.0, last_end - stream_offset(first, start)) or None
    return spans


@contextmanager
def copy_args(ffmpeg, files, profile):
    with media_scratch() as manifest:
        with manifest.open('w', encoding='utf-8', newline='\n') as handle:
            for path in files:
                name = path.absolute().as_posix()
                if '\n' in name or '\r' in name:
                    raise ValueError('快速拼接不支持文件名中含有换行符，请改用重新编码')
                name = name.replace("'", r"'\''")
                handle.write(f"file '{name}'\n")
        args = [ffmpeg, '-y', '-f', 'concat', '-safe', '0', '-i', str(manifest),
                '-map', f"0:{main_video(profile)['index']}"]
        audio = select_audio(profile)
        if audio:
            args += ['-map', f"0:{audio['index']}"]
        yield [*args, '-c', 'copy']


def transcode_args(ffmpeg, files, profiles, target, options):
    videos = [main_video(profile) for profile in profiles]
    fps = Fraction(frame_rate(videos[0]) or '30')
    durations = [_picture_duration(profile, video, fps) for profile, video in zip(profiles, videos, strict=True)]
    if any(value <= 0 for value in durations):
        raise ValueError('无法确认全部输入的时长，请先修复或转换异常视频')
    tracks = [select_audio(profile) for profile in profiles]
    width, height = screen_size(videos[0])
    width, height = width // 2 * 2, height // 2 * 2
    audio = any(tracks)
    args = [ffmpeg, '-y']
    filters, inputs = [], []
    for index, path in enumerate(files):
        args += ['-i', str(path.absolute())]
        scaled_width, scaled_height = fit_size(videos[index], width, height)
        filters.append(
            f"[{index}:{videos[index]['index']}]setpts=PTS-STARTPTS,"
            f'scale={scaled_width}:{scaled_height},setsar=1,'
            f'pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,fps={fps}:round=near,format=yuv420p[v{index}]'
        )
        inputs.append(f'[v{index}]')
        if audio:
            offset = _audio_offset(profiles[index], videos[index], tracks[index])
            filters.append(_audio_filter(index, tracks[index], offset, durations[index]))
            inputs.append(f'[a{index}]')
    filters.append(''.join(inputs) + f'concat=n={len(files)}:v=1:a={int(audio)}[v]' + ('[a]' if audio else ''))
    args += ['-filter_complex', ';'.join(filters), '-map', '[v]']
    if audio:
        args += ['-map', '[a]']
    vcodec = options.get('videoCodec') or ('libvpx-vp9' if target == 'webm' else 'libx264')
    acodec = options.get('audioCodec') or ('libopus' if target == 'webm' else 'aac')
    crf = integer(options.get('crf'), '画质参数', 22, maximum=51 if vcodec in {'libx264', 'libx265'} else 63)
    args += ['-c:v', vcodec, '-crf', str(crf), '-pix_fmt', 'yuv420p']
    if vcodec in {'libx264', 'libx265'}:
        args += ['-preset', str(options.get('preset') or 'medium')]
    if audio:
        args += ['-c:a', acodec]
    return args
