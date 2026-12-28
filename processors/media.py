import os
import re
import json
import shutil
import struct
import subprocess
import tempfile
from collections import Counter
import mutagen
from mutagen.id3 import ID3, ID3NoHeaderError
from mutagen.flac import FLAC
from mutagen.mp4 import MP4


SUPPORTED_AUDIO_EXTENSIONS = (
    '.mp3',
    '.flac',
    '.ogg',
    '.opus',
    '.m4a',
    '.aac',
    '.wma',
    '.wav',
    '.aiff',
    '.aif',
    '.wv',
    '.ape',
    '.asf',
)
SUPPORTED_VIDEO_EXTENSIONS = (
    '.mp4',
    '.m4v',
    '.mov',
    '.mkv',
    '.webm',
    '.avi',
    '.flv',
    '.wmv',
    '.ts',
    '.mts',
    '.m2ts',
    '.3gp',
    '.ogv',
    '.mpg',
    '.mpeg',
)
SUPPORTED_MEDIA_EXTENSIONS = SUPPORTED_AUDIO_EXTENSIONS + SUPPORTED_VIDEO_EXTENSIONS

TARGET_VIDEO_FORMATS = ('.mp4', '.mkv', '.webm', '.mov', '.avi')
TARGET_AUDIO_FORMATS = ('.mp3', '.m4a', '.aac', '.ogg', '.opus', '.flac', '.wav')

MEDIA_RESOLUTION_PRESETS = {
    '1': 640,
    '2': 854,
    '3': 1280,
    '4': 1920,
    '5': 2560,
    '6': 3840,
}


def is_ffmpeg_available():
    return shutil.which('ffmpeg') is not None


def print_ffmpeg_unavailable_notice():
    print('Using media tools is not available (ffmpeg not found in PATH).')
    print('Image tools will still work, but audio/video processing and full video metadata stripping require ffmpeg.')
    print('How to install ffmpeg:')
    print('  Windows: winget install Gyan.FFmpeg  (or choco install ffmpeg)')
    print('  macOS:   brew install ffmpeg')
    print('  Linux:   sudo apt install ffmpeg')
    print('After installation, restart your terminal and make sure ffmpeg is added to your system PATH.')


def is_video_file(path):
    return os.path.splitext(path)[1].lower() in SUPPORTED_VIDEO_EXTENSIONS


def is_audio_file(path):
    return os.path.splitext(path)[1].lower() in SUPPORTED_AUDIO_EXTENSIONS


def is_media_file(path):
    return os.path.splitext(path)[1].lower() in SUPPORTED_MEDIA_EXTENSIONS


def format_bitrate(bps):
    if bps is None or bps <= 0:
        return None
    if bps < 1000:
        return f'{int(bps)}bps'
    if bps < 1_000_000:
        return f'{round(bps / 1000)}k'
    val = bps / 1_000_000
    text = f'{val:.1f}'.rstrip('0').rstrip('.')
    return f'{text}M'


def _probe_media_file(path, ffprobe):
    res_label = None
    v_bps = None
    a_bps = None
    if ffprobe:
        try:
            cmd = [
                ffprobe,
                '-v',
                'quiet',
                '-print_format',
                'json',
                '-show_format',
                '-show_streams',
                path,
            ]
            result = subprocess.run(cmd, capture_output=True, text=True)
            if result.returncode == 0 and result.stdout:
                data = json.loads(result.stdout)
                fmt_bitrate = data.get('format', {}).get('bit_rate')
                fmt_bps = int(fmt_bitrate) if fmt_bitrate and str(fmt_bitrate).isdigit() else None
                for stream in data.get('streams', []):
                    codec_type = stream.get('codec_type')
                    disposition = stream.get('disposition', {})
                    if codec_type == 'video' and not disposition.get('attached_pic') and res_label is None:
                        w = stream.get('width')
                        h = stream.get('height')
                        if w and h:
                            rotation = 0
                            tags = stream.get('tags', {})
                            if 'rotate' in tags:
                                try:
                                    rotation = int(tags['rotate'])
                                except ValueError:
                                    rotation = 0
                            else:
                                for side in stream.get('side_data_list', []):
                                    if 'rotation' in side:
                                        try:
                                            rotation = int(side['rotation'])
                                        except (ValueError, TypeError):
                                            rotation = 0
                                        break
                            if abs(rotation) in (90, 270):
                                w, h = h, w
                            res_label = f'{w}x{h}'
                        s_br = stream.get('bit_rate')
                        if s_br and str(s_br).isdigit():
                            v_bps = int(s_br)
                    elif codec_type == 'audio' and a_bps is None:
                        s_br = stream.get('bit_rate')
                        if s_br and str(s_br).isdigit():
                            a_bps = int(s_br)
                if is_video_file(path) and v_bps is None and fmt_bps is not None:
                    v_bps = fmt_bps
                if is_audio_file(path) and a_bps is None and fmt_bps is not None:
                    a_bps = fmt_bps
        except Exception:
            pass
    if a_bps is None and is_audio_file(path):
        try:
            audio = mutagen.File(path)
            if audio is not None and getattr(audio, 'info', None) is not None:
                br = getattr(audio.info, 'bitrate', None)
                if br and br > 0:
                    a_bps = int(br)
        except Exception:
            pass
    return res_label, v_bps, a_bps


def inspect_media(root_path):
    resolutions = Counter()
    video_bitrates = Counter()
    audio_bitrates = Counter()
    video_formats = Counter()
    audio_formats = Counter()
    ffprobe = shutil.which('ffprobe')
    for current_path, folders, files in os.walk(root_path):
        for file in files:
            ext = os.path.splitext(file)[1].lower()
            is_vid = ext in SUPPORTED_VIDEO_EXTENSIONS
            is_aud = ext in SUPPORTED_AUDIO_EXTENSIONS
            if not (is_vid or is_aud):
                continue
            if is_vid:
                video_formats[ext.lstrip('.')] += 1
            else:
                audio_formats[ext.lstrip('.')] += 1
            full_path = os.path.join(current_path, file)
            res_label, v_bps, a_bps = _probe_media_file(full_path, ffprobe)
            if res_label:
                resolutions[res_label] += 1
            if v_bps:
                label = format_bitrate(v_bps)
                if label:
                    video_bitrates[label] += 1
            if a_bps:
                label = format_bitrate(a_bps)
                if label:
                    audio_bitrates[label] += 1
    return resolutions, video_bitrates, audio_bitrates, video_formats, audio_formats


def _parse_single_media_format(token, allow_video = True):
    value = token.strip().lower().lstrip('.')
    if value in ('', '-', 'none', 'skip'):
        return None
    candidate = f'.{value}'
    if candidate in TARGET_AUDIO_FORMATS:
        return candidate
    if allow_video and candidate in TARGET_VIDEO_FORMATS:
        return candidate
    return False


def parse_target_media_format(raw_value):
    value = raw_value.strip()
    if not value:
        return None
    separator = '/' if '/' in value else ('|' if '|' in value else None)
    if separator is not None:
        v_raw, a_raw = value.split(separator, 1)
        v_fmt = _parse_single_media_format(v_raw, allow_video=True)
        a_fmt = _parse_single_media_format(a_raw, allow_video=False)
        if v_fmt is False or a_fmt is False:
            print('Invalid media format! Keeping original formats.')
            return None
        if v_fmt is None and a_fmt is None:
            return None
        return {'video': v_fmt, 'audio': a_fmt}
    single = _parse_single_media_format(value, allow_video=True)
    if single is False:
        print('Invalid media format! Keeping original formats.')
        return None
    if single is None:
        return None
    if single in TARGET_VIDEO_FORMATS:
        return {'video': single, 'audio': None}
    return {'video': single, 'audio': single}


def resolve_target_media_ext(src_path, target_media_format):
    if target_media_format is None:
        return None
    ext = os.path.splitext(src_path)[1].lower()
    is_vid = ext in SUPPORTED_VIDEO_EXTENSIONS
    is_aud = ext in SUPPORTED_AUDIO_EXTENSIONS
    if not (is_vid or is_aud):
        return None
    if isinstance(target_media_format, dict):
        return target_media_format.get('video') if is_vid else target_media_format.get('audio')
    if isinstance(target_media_format, str):
        if is_vid and (target_media_format in TARGET_VIDEO_FORMATS or target_media_format in TARGET_AUDIO_FORMATS):
            return target_media_format
        if is_aud and target_media_format in TARGET_AUDIO_FORMATS:
            return target_media_format
    return None


def parse_media_resolution(raw_value, allow_presets = True):
    value = raw_value.strip().lower()
    if not value:
        return None
    if allow_presets and value in MEDIA_RESOLUTION_PRESETS:
        return ('width', MEDIA_RESOLUTION_PRESETS[value])
    if value.endswith('%'):
        try:
            percent = float(value[:-1])
            if percent > 0:
                return ('percent', percent / 100.0)
        except ValueError:
            pass
    elif value.endswith('p') and value[:-1].isdigit():
        height = int(value[:-1])
        if height > 0:
            return ('height', height)
    elif 'x' in value:
        parts = value.split('x', 1)
        try:
            width = int(parts[0])
            height = int(parts[1])
            if width > 0 and height > 0:
                return ('exact', (width, height))
        except ValueError:
            pass
    else:
        try:
            width = int(value)
            if width > 0:
                return ('width', width)
        except ValueError:
            pass
    print('Invalid video resolution format! Skipping resolution change.')
    return None


def _parse_single_bitrate(token):
    value = token.strip().lower()
    if value in ('', '-', 'none', 'skip'):
        return None, None
    match = re.fullmatch(r'(\d+(?:\.\d+)?)\s*(k|kbps|m|mbps|bps)?', value)
    if not match:
        return False, None
    num = float(match.group(1))
    unit = match.group(2) or 'k'
    if num <= 0:
        return False, None
    if unit in ('m', 'mbps'):
        bps = int(round(num * 1_000_000))
    elif unit in ('k', 'kbps'):
        bps = int(round(num * 1000))
    else:
        bps = int(round(num))
    if bps < 1000:
        return f'{bps}', bps
    kbps = max(1, round(bps / 1000))
    return f'{kbps}k', kbps * 1000


def parse_media_bitrate(raw_value):
    value = raw_value.strip()
    if not value:
        return None
    if '/' in value:
        v_raw, a_raw = value.split('/', 1)
        v_str, v_bps = _parse_single_bitrate(v_raw)
        a_str, a_bps = _parse_single_bitrate(a_raw)
        if v_str is False or a_str is False:
            print('Invalid bitrate format! Keeping original bitrate.')
            return None
        if v_str is None and a_str is None:
            return None
        return {
            'video': v_str,
            'video_bps': v_bps,
            'audio': a_str,
            'audio_bps': a_bps,
            'single': False,
        }
    s_str, s_bps = _parse_single_bitrate(value)
    if s_str is False:
        print('Invalid bitrate format! Keeping original bitrate.')
        return None
    if s_str is None:
        return None
    return {
        'video': s_str,
        'video_bps': s_bps,
        'audio': s_str,
        'audio_bps': s_bps,
        'single': True,
    }


def media_transform_applies(src_path, compress_quality = 100, resize_params = None, bitrate_params = None, target_media_format = None):
    ext = os.path.splitext(src_path)[1].lower()
    is_vid = ext in SUPPORTED_VIDEO_EXTENSIONS
    is_aud = ext in SUPPORTED_AUDIO_EXTENSIONS
    if not (is_vid or is_aud):
        return False
    resolved_ext = resolve_target_media_ext(src_path, target_media_format)
    if resolved_ext is not None and resolved_ext != ext:
        return True
    if compress_quality != 100:
        return True
    if is_vid and resize_params is not None:
        return True
    if bitrate_params is not None:
        if is_vid and (bitrate_params.get('video') or bitrate_params.get('audio')):
            return True
        if is_aud and bitrate_params.get('audio'):
            return True
    return False


def _clamp_audio_bitrate(bitrate_str, bitrate_bps, codec):
    if not bitrate_str or not bitrate_bps:
        return bitrate_str
    if codec == 'libmp3lame':
        clamped = max(32_000, min(320_000, bitrate_bps))
        return f'{round(clamped / 1000)}k'
    if codec == 'libopus':
        clamped = max(16_000, min(510_000, bitrate_bps))
        return f'{round(clamped / 1000)}k'
    if codec == 'aac':
        clamped = max(32_000, min(512_000, bitrate_bps))
        return f'{round(clamped / 1000)}k'
    return bitrate_str


def _build_scale_filter(resize_params):
    mode, value = resize_params
    if mode == 'width':
        return f"scale=w='trunc(min(iw,{value})/2)*2':h=-2"
    if mode == 'height':
        return f"scale=w=-2:h='trunc(min(ih,{value})/2)*2'"
    if mode == 'percent':
        return f"scale=w='max(2,trunc(iw*{value}/2)*2)':h='max(2,trunc(ih*{value}/2)*2)'"
    w, h = value
    w_even = max(2, w - (w % 2))
    h_even = max(2, h - (h % 2))
    return f'scale={w_even}:{h_even}'


def build_ffmpeg_command(
    ffmpeg,
    src_path,
    dst_path,
    dst_ext,
    compress_quality = 100,
    resize_params = None,
    bitrate_params = None,
    strip_metadata = True,
):
    src_ext = os.path.splitext(src_path)[1].lower()
    dst_is_audio = (dst_ext in TARGET_AUDIO_FORMATS) or (src_ext in SUPPORTED_AUDIO_EXTENSIONS)
    cmd = [ffmpeg, '-y', '-loglevel', 'error', '-i', src_path]
    if dst_is_audio:
        cmd.append('-vn')
        audio_codec_map = {
            '.mp3': 'libmp3lame',
            '.m4a': 'aac',
            '.aac': 'aac',
            '.ogg': 'libvorbis',
            '.opus': 'libopus',
            '.flac': 'flac',
            '.wav': 'pcm_s16le',
            '.wma': 'wmav2',
        }
        audio_codec = audio_codec_map.get(dst_ext, 'aac')
        cmd.extend(['-c:a', audio_codec])
        audio_br = bitrate_params.get('audio') if bitrate_params else None
        audio_bps = bitrate_params.get('audio_bps') if bitrate_params else None
        if audio_codec == 'flac':
            level = 8 if compress_quality == 100 else max(0, min(12, round((100 - compress_quality) / 8) + 4))
            cmd.extend(['-compression_level', str(level)])
        elif audio_codec == 'pcm_s16le':
            pass
        elif audio_br:
            cmd.extend(['-b:a', _clamp_audio_bitrate(audio_br, audio_bps, audio_codec)])
        elif compress_quality != 100:
            if audio_codec == 'libmp3lame':
                qa = max(0, min(9, round((100 - compress_quality) / 11)))
                cmd.extend(['-q:a', str(qa)])
            elif audio_codec == 'libvorbis':
                qa = max(0, min(10, round(compress_quality / 10)))
                cmd.extend(['-q:a', str(qa)])
            elif audio_codec == 'libopus':
                kbps = max(32, min(256, round(32 + compress_quality * 2.0)))
                cmd.extend(['-b:a', f'{kbps}k'])
            else:
                kbps = max(48, min(320, round(48 + compress_quality * 2.5)))
                cmd.extend(['-b:a', f'{kbps}k'])
        else:
            if audio_codec == 'libmp3lame':
                cmd.extend(['-q:a', '2'])
            elif audio_codec == 'libvorbis':
                cmd.extend(['-q:a', '5'])
            elif audio_codec == 'libopus':
                cmd.extend(['-b:a', '128k'])
            else:
                cmd.extend(['-b:a', '192k'])
    else:
        cmd.extend(['-map', '0:v:0?', '-map', '0:a?'])
        video_br = bitrate_params.get('video') if bitrate_params else None
        audio_br = None if (bitrate_params and bitrate_params.get('single')) else (bitrate_params.get('audio') if bitrate_params else None)
        audio_bps = None if (bitrate_params and bitrate_params.get('single')) else (bitrate_params.get('audio_bps') if bitrate_params else None)
        reencode_video = (
            compress_quality != 100
            or resize_params is not None
            or video_br is not None
            or src_ext != dst_ext
        )
        if reencode_video:
            if dst_ext == '.webm':
                video_codec = 'libvpx-vp9'
            elif dst_ext == '.avi':
                video_codec = 'mpeg4'
            else:
                video_codec = 'libx264'
            cmd.extend(['-c:v', video_codec])
            if video_codec == 'libx264':
                cmd.extend(['-pix_fmt', 'yuv420p', '-preset', 'medium'])
            elif video_codec == 'libvpx-vp9':
                cmd.extend(['-row-mt', '1', '-cpu-used', '2'])
            if resize_params is not None:
                cmd.extend(['-vf', _build_scale_filter(resize_params)])
            if video_br:
                cmd.extend(['-b:v', video_br])
            elif compress_quality != 100:
                if video_codec == 'libx264':
                    crf = max(16, min(42, round(42 - (compress_quality / 100.0) * 26)))
                    cmd.extend(['-crf', str(crf)])
                elif video_codec == 'libvpx-vp9':
                    crf = max(16, min(50, round(50 - (compress_quality / 100.0) * 34)))
                    cmd.extend(['-crf', str(crf), '-b:v', '0'])
                else:
                    qv = max(2, min(31, round(31 - (compress_quality / 100.0) * 29)))
                    cmd.extend(['-q:v', str(qv)])
            else:
                if video_codec == 'libx264':
                    cmd.extend(['-crf', '20'])
                elif video_codec == 'libvpx-vp9':
                    cmd.extend(['-crf', '24', '-b:v', '0'])
                else:
                    cmd.extend(['-q:v', '4'])
        else:
            cmd.extend(['-c:v', 'copy'])
        reencode_audio = (
            audio_br is not None
            or compress_quality != 100
            or src_ext != dst_ext
        )
        if reencode_audio:
            if dst_ext == '.webm':
                v_audio_codec = 'libopus'
            elif dst_ext == '.avi':
                v_audio_codec = 'libmp3lame'
            else:
                v_audio_codec = 'aac'
            cmd.extend(['-c:a', v_audio_codec])
            if audio_br:
                cmd.extend(['-b:a', _clamp_audio_bitrate(audio_br, audio_bps, v_audio_codec)])
            elif compress_quality != 100:
                kbps = max(64, min(256, round(64 + compress_quality * 1.6)))
                cmd.extend(['-b:a', f'{kbps}k'])
            else:
                cmd.extend(['-b:a', '128k' if v_audio_codec == 'libopus' else '192k'])
        else:
            cmd.extend(['-c:a', 'copy'])
        if dst_ext in ('.mp4', '.mov', '.m4v'):
            cmd.extend(['-movflags', '+faststart'])
    if strip_metadata:
        cmd.extend(['-map_metadata', '-1', '-map_chapters', '-1', '-fflags', '+bitexact'])
    else:
        cmd.extend(['-map_metadata', '0'])
    cmd.append(dst_path)
    return cmd


def process_media(
    src_path,
    dst_path,
    compress_quality = 100,
    resize_params = None,
    bitrate_params = None,
    strip_metadata = True,
):
    ffmpeg = shutil.which('ffmpeg')
    if not ffmpeg:
        print(f'Process media error (ffmpeg not found): {src_path}')
        return False
    tmp_path = None
    try:
        src_ext = os.path.splitext(src_path)[1].lower()
        dst_ext = os.path.splitext(dst_path)[1].lower()
        src_size = os.path.getsize(src_path)
        same_format_only_compress = (
            src_ext == dst_ext
            and resize_params is None
            and bitrate_params is None
            and compress_quality != 100
        )
        dst_dir = os.path.dirname(os.path.abspath(dst_path))
        fd, tmp_path = tempfile.mkstemp(dir=dst_dir, suffix=dst_ext)
        os.close(fd)
        cmd = build_ffmpeg_command(
            ffmpeg,
            src_path,
            tmp_path,
            dst_ext,
            compress_quality=compress_quality,
            resize_params=resize_params,
            bitrate_params=bitrate_params,
            strip_metadata=strip_metadata,
        )
        result = subprocess.run(cmd, capture_output=True, text=True)
        if result.returncode == 0 and os.path.exists(tmp_path) and os.path.getsize(tmp_path) > 0:
            if same_format_only_compress and os.path.getsize(tmp_path) >= src_size:
                os.remove(tmp_path)
                tmp_path = None
                if os.path.abspath(src_path) != os.path.abspath(dst_path):
                    shutil.copyfile(src_path, dst_path)
                if strip_metadata:
                    strip_media_metadata(dst_path)
                return True
            os.replace(tmp_path, dst_path)
            return True
        if tmp_path and os.path.exists(tmp_path):
            os.remove(tmp_path)
        err_msg = (result.stderr or '').strip().splitlines()[-1] if result.stderr else 'ffmpeg failed'
        print(f'Process media error {src_path}: {err_msg}')
        return False
    except Exception as e:
        if tmp_path and os.path.exists(tmp_path):
            os.remove(tmp_path)
        print(f'Process media error {src_path}: {e}')
        return False


def _strip_wav_riff_metadata(path):
    with open(path, 'rb') as f:
        data = f.read()
    if len(data) < 12 or data[:4] != b'RIFF' or data[8:12] != b'WAVE':
        return False
    out = bytearray(b'RIFF\x00\x00\x00\x00WAVE')
    pos = 12
    n = len(data)
    drop_chunks = {b'LIST', b'id3 ', b'ID3 ', b'iXML', b'bext', b'DISP'}
    while pos + 8 <= n:
        fourcc = data[pos:pos + 4]
        chunk_size = struct.unpack('<I', data[pos + 4:pos + 8])[0]
        padded_size = chunk_size + (chunk_size % 2)
        chunk_end = pos + 8 + padded_size
        if chunk_end > n:
            return False
        if fourcc not in drop_chunks:
            out.extend(data[pos:chunk_end])
        pos = chunk_end
    out[4:8] = struct.pack('<I', len(out) - 8)
    directory = os.path.dirname(os.path.abspath(path))
    fd, tmp_path = tempfile.mkstemp(dir=directory, suffix='.wav')
    try:
        with os.fdopen(fd, 'wb') as f:
            f.write(out)
        os.replace(tmp_path, path)
        return True
    except Exception:
        if os.path.exists(tmp_path):
            os.remove(tmp_path)
        raise


def _strip_with_ffmpeg(path):
    ffmpeg = shutil.which('ffmpeg')
    if not ffmpeg:
        return None
    directory = os.path.dirname(os.path.abspath(path))
    ext = os.path.splitext(path)[1].lower()
    fd, tmp_path = tempfile.mkstemp(dir=directory, suffix=ext)
    os.close(fd)
    try:
        cmd_primary = [
            ffmpeg,
            '-y',
            '-loglevel',
            'error',
            '-i',
            path,
            '-map',
            '0',
            '-map_metadata',
            '-1',
            '-map_chapters',
            '-1',
            '-fflags',
            '+bitexact',
            '-c',
            'copy',
            tmp_path,
        ]
        result = subprocess.run(cmd_primary, capture_output=True, text=True)
        if result.returncode != 0 or not os.path.exists(tmp_path) or os.path.getsize(tmp_path) == 0:
            cmd_fallback = [
                ffmpeg,
                '-y',
                '-loglevel',
                'error',
                '-i',
                path,
                '-map',
                '0:v?',
                '-map',
                '0:a?',
                '-map',
                '0:s?',
                '-map_metadata',
                '-1',
                '-map_chapters',
                '-1',
                '-fflags',
                '+bitexact',
                '-c',
                'copy',
                tmp_path,
            ]
            result = subprocess.run(cmd_fallback, capture_output=True, text=True)
        if result.returncode == 0 and os.path.exists(tmp_path) and os.path.getsize(tmp_path) > 0:
            os.replace(tmp_path, path)
            return True
        if os.path.exists(tmp_path):
            os.remove(tmp_path)
        return False
    except Exception:
        if os.path.exists(tmp_path):
            os.remove(tmp_path)
        raise


def _strip_audio_metadata(path):
    ext = os.path.splitext(path)[1].lower()
    if ext == '.wav':
        return _strip_wav_riff_metadata(path)
    if ext == '.mp3':
        try:
            id3 = ID3(path)
            id3.delete()
        except ID3NoHeaderError:
            pass
        audio = mutagen.File(path)
        if audio is not None:
            audio.delete()
        return True
    if ext == '.flac':
        audio = FLAC(path)
        audio.clear_pictures()
        audio.delete()
        audio.save()
        return True
    audio = mutagen.File(path)
    if audio is not None:
        audio.delete()
        return True
    ffmpeg_result = _strip_with_ffmpeg(path)
    return bool(ffmpeg_result)


def _strip_video_metadata(path):
    ffmpeg_result = _strip_with_ffmpeg(path)
    if ffmpeg_result is True:
        return True
    ext = os.path.splitext(path)[1].lower()
    if ext in ('.mp4', '.m4v', '.mov'):
        mp4 = MP4(path)
        mp4.delete()
        return True
    if ffmpeg_result is None:
        print(f'Skipping video metadata strip (ffmpeg not found): {path}')
    return False


def strip_media_metadata(path):
    try:
        ext = os.path.splitext(path)[1].lower()
        if ext in SUPPORTED_AUDIO_EXTENSIONS:
            return _strip_audio_metadata(path)
        if ext in SUPPORTED_VIDEO_EXTENSIONS:
            return _strip_video_metadata(path)
        return False
    except Exception as e:
        print(f'Strip media metadata error {path}: {e}')
        return False
