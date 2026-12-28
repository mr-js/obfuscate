import os
import io
import shutil
import struct
import tempfile
from collections import Counter
from PIL import Image, ImageOps


SUPPORTED_IMAGE_EXTENSIONS = (
    '.jpg',
    '.jpeg',
    '.png',
    '.webp',
    '.bmp',
    '.ico',
    '.tif',
    '.tiff',
    '.gif',
)

RESIZE_PRESETS = {
    '1': 1024,
    '2': 1280,
    '3': 1366,
    '4': 1600,
    '5': 1920,
    '6': 2560,
    '7': 2880,
    '8': 3072,
    '9': 3840,
}

ICO_SIZES = (256, 128, 64, 48, 32, 24, 16)
PNG_METADATA_CHUNKS = {b'tEXt', b'zTXt', b'iTXt', b'eXIf', b'tIME'}


def get_color_depth_label(mode):
    mode_map = {
        '1': '1-bit (1)',
        'L': '8-bit gray (L)',
        'P': '8-bit palette (P)',
        'LA': '16-bit (LA)',
        'RGB': '24-bit (RGB)',
        'RGBA': '32-bit (RGBA)',
        'CMYK': '32-bit (CMYK)',
        'YCbCr': '24-bit (YCbCr)',
        'I': '32-bit (I)',
        'F': '32-bit (F)',
    }
    return mode_map.get(mode, mode)


def inspect_images(root_path):
    resolutions = Counter()
    depths = Counter()
    formats = Counter()
    for current_path, folders, files in os.walk(root_path):
        for file in files:
            ext = os.path.splitext(file)[1].lower()
            if ext in SUPPORTED_IMAGE_EXTENSIONS:
                formats[ext.lstrip('.')] += 1
                full_path = os.path.join(current_path, file)
                try:
                    with Image.open(full_path) as img:
                        w, h = img.size
                        orientation = img.getexif().get(274)
                        if orientation in (5, 6, 7, 8):
                            w, h = h, w
                        if ext == '.ico' and img.info.get('sizes'):
                            ico_dims = sorted({s[0] for s in img.info['sizes']}, reverse=True)
                            res_label = f'{w}x{h} {ico_dims}'
                        else:
                            res_label = f'{w}x{h}'
                        resolutions[res_label] += 1
                        depths[get_color_depth_label(img.mode)] += 1
                except Exception:
                    pass
    return resolutions, depths, formats


def parse_target_format(raw_value):
    value = raw_value.strip().lower().lstrip('.')
    if not value:
        return None
    format_map = {
        'png': '.png',
        'jpg': '.jpg',
        'jpeg': '.jpg',
        'webp': '.webp',
        'ico': '.ico',
    }
    if value in format_map:
        return format_map[value]
    print('Invalid format! Keeping original formats.')
    return None


def parse_resize(raw_value, allow_presets = True):
    value = raw_value.strip().lower()
    if not value:
        return None
    if allow_presets and value in RESIZE_PRESETS:
        return ('width', RESIZE_PRESETS[value])
    if value.endswith('%'):
        try:
            percent = float(value[:-1])
            if percent > 0:
                return ('percent', percent / 100.0)
        except ValueError:
            pass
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
    print('Invalid resize format! Skipping resize.')
    return None


def parse_color_depth(raw_value):
    value = raw_value.strip().lower()
    if not value:
        return None
    if value in ('32', '24', '8', 'gray', '1'):
        return value
    print('Invalid color depth value! Keeping original color depth.')
    return None


def _is_lossless_webp(path):
    try:
        with open(path, 'rb') as f:
            data = f.read()
        if len(data) < 16 or data[:4] != b'RIFF' or data[8:12] != b'WEBP':
            return False
        pos = 12
        n = len(data)
        while pos + 8 <= n:
            fourcc = data[pos:pos + 4]
            chunk_size = struct.unpack('<I', data[pos + 4:pos + 8])[0]
            if fourcc == b'VP8L':
                return True
            if fourcc == b'VP8 ':
                return False
            pos += 8 + chunk_size + (chunk_size % 2)
    except Exception:
        pass
    return False


def _drop_opaque_alpha(img, color_depth = None):
    if color_depth == '32':
        return img
    if img.mode == 'RGBA':
        if img.getchannel('A').getextrema()[0] == 255:
            return img.convert('RGB')
    elif img.mode == 'LA':
        if img.getchannel('A').getextrema()[0] == 255:
            return img.convert('L')
    return img


def _flatten_to_rgb(img):
    if img.mode in ('RGBA', 'LA') or (img.mode == 'P' and 'transparency' in img.info):
        rgba = img.convert('RGBA')
        bg = Image.new('RGB', rgba.size, (255, 255, 255))
        bg.paste(rgba, mask=rgba.getchannel('A'))
        return bg
    return img.convert('RGB')


def _apply_frame_transforms(frame, resize_params, color_depth, resample, quantize_method):
    if resize_params is not None:
        mode, value = resize_params
        if mode == 'percent':
            new_w = max(1, int(round(frame.width * value)))
            new_h = max(1, int(round(frame.height * value)))
            frame = frame.resize((new_w, new_h), resample)
        elif mode == 'width':
            if frame.width > value:
                new_w = value
                new_h = max(1, int(round(frame.height * (value / frame.width))))
                frame = frame.resize((new_w, new_h), resample)
        elif mode == 'exact':
            frame = frame.resize(value, resample)
    if color_depth == '32':
        frame = frame.convert('RGBA')
    elif color_depth == '24':
        frame = _flatten_to_rgb(frame)
    elif color_depth == '8':
        if frame.mode not in ('RGB', 'RGBA'):
            frame = frame.convert('RGBA' if 'A' in frame.mode else 'RGB')
        frame = frame.quantize(colors=256, method=quantize_method)
    elif color_depth == 'gray':
        frame = frame.convert('L')
    elif color_depth == '1':
        frame = frame.convert('1')
    return frame


def _atomic_write_bytes(path, data):
    directory = os.path.dirname(os.path.abspath(path))
    fd, tmp_path = tempfile.mkstemp(dir=directory, suffix='.tmp')
    try:
        with os.fdopen(fd, 'wb') as f:
            f.write(data)
        os.replace(tmp_path, path)
        return True
    except Exception:
        if os.path.exists(tmp_path):
            os.remove(tmp_path)
        raise


def _strip_jpeg_lossless(path):
    with open(path, 'rb') as f:
        data = f.read()
    if len(data) < 4 or data[:2] != b'\xff\xd8':
        return False
    out = bytearray(b'\xff\xd8')
    pos = 2
    n = len(data)
    while pos < n:
        if data[pos] != 0xFF:
            return False
        while pos < n and data[pos] == 0xFF:
            pos += 1
        if pos >= n:
            break
        marker = data[pos]
        pos += 1
        if marker == 0xD9:
            out.extend(b'\xff\xd9')
            break
        if marker == 0xDA:
            out.extend(b'\xff\xda')
            out.extend(data[pos:])
            break
        if 0xD0 <= marker <= 0xD8 or marker == 0x01:
            out.extend(bytes([0xFF, marker]))
            continue
        if pos + 2 > n:
            return False
        seg_len = struct.unpack('>H', data[pos:pos + 2])[0]
        if seg_len < 2 or pos + seg_len > n:
            return False
        is_metadata = (0xE1 <= marker <= 0xED) or marker == 0xEF or marker == 0xFE
        if not is_metadata:
            out.extend(bytes([0xFF, marker]))
            out.extend(data[pos:pos + seg_len])
        pos += seg_len
    return _atomic_write_bytes(path, bytes(out))


def _strip_png_lossless(path):
    with open(path, 'rb') as f:
        data = f.read()
    if len(data) < 8 or data[:8] != b'\x89PNG\r\n\x1a\n':
        return False
    out = bytearray(data[:8])
    pos = 8
    n = len(data)
    while pos + 12 <= n:
        length = struct.unpack('>I', data[pos:pos + 4])[0]
        chunk_type = data[pos + 4:pos + 8]
        chunk_end = pos + 12 + length
        if chunk_end > n:
            return False
        if chunk_type not in PNG_METADATA_CHUNKS:
            out.extend(data[pos:chunk_end])
        pos = chunk_end
    return _atomic_write_bytes(path, bytes(out))


def _strip_webp_lossless(path):
    with open(path, 'rb') as f:
        data = f.read()
    if len(data) < 12 or data[:4] != b'RIFF' or data[8:12] != b'WEBP':
        return False
    out = bytearray(b'RIFF\x00\x00\x00\x00WEBP')
    pos = 12
    n = len(data)
    while pos + 8 <= n:
        fourcc = data[pos:pos + 4]
        chunk_size = struct.unpack('<I', data[pos + 4:pos + 8])[0]
        padded_size = chunk_size + (chunk_size % 2)
        chunk_end = pos + 8 + padded_size
        if chunk_end > n:
            return False
        if fourcc not in (b'EXIF', b'XMP '):
            if fourcc == b'VP8X' and chunk_size >= 1:
                payload = bytearray(data[pos + 8:chunk_end])
                payload[0] &= ~0x0C
                out.extend(fourcc)
                out.extend(struct.pack('<I', chunk_size))
                out.extend(payload)
            else:
                out.extend(data[pos:chunk_end])
        pos = chunk_end
    out[4:8] = struct.pack('<I', len(out) - 8)
    return _atomic_write_bytes(path, bytes(out))


def strip_image_metadata(path):
    try:
        ext = os.path.splitext(path)[1].lower()
        if ext in ('.jpg', '.jpeg'):
            orientation = None
            with Image.open(path) as img:
                orientation = img.getexif().get(274)
            if orientation in (2, 3, 4, 5, 6, 7, 8):
                return process_image(path, path, compress_quality=95, strip_metadata=True)
            if _strip_jpeg_lossless(path):
                return True
            return process_image(path, path, compress_quality=95, strip_metadata=True)
        if ext == '.png':
            if _strip_png_lossless(path):
                return True
            return process_image(path, path, compress_quality=100, strip_metadata=True)
        if ext == '.webp':
            if _strip_webp_lossless(path):
                return True
            return process_image(path, path, compress_quality=100, strip_metadata=True)
        if ext == '.gif':
            directory = os.path.dirname(os.path.abspath(path))
            fd, tmp_path = tempfile.mkstemp(dir=directory, suffix='.gif')
            os.close(fd)
            try:
                with Image.open(path) as img:
                    if getattr(img, 'is_animated', False) and getattr(img, 'n_frames', 1) > 1:
                        frames = []
                        durations = []
                        for i in range(img.n_frames):
                            img.seek(i)
                            frames.append(img.copy())
                            durations.append(img.info.get('duration', 100))
                        save_kwargs = {
                            'save_all': True,
                            'append_images': frames[1:],
                            'duration': durations,
                            'loop': img.info.get('loop', 0),
                        }
                        if 'disposal' in img.info:
                            save_kwargs['disposal'] = img.info['disposal']
                        frames[0].save(tmp_path, 'GIF', **save_kwargs)
                    else:
                        img.save(tmp_path, 'GIF')
                os.replace(tmp_path, path)
                return True
            except Exception:
                if os.path.exists(tmp_path):
                    os.remove(tmp_path)
                raise
        if ext in ('.tif', '.tiff', '.bmp', '.ico'):
            return process_image(path, path, compress_quality=100, strip_metadata=True)
        return False
    except Exception as e:
        print(f'Strip image metadata error {path}: {e}')
        return False


def save_ico(img, path, resample):
    if img.mode != 'RGBA':
        img = img.convert('RGBA')
    if img.width != img.height:
        side = max(img.width, img.height)
        square = Image.new('RGBA', (side, side), (0, 0, 0, 0))
        square.paste(img, ((side - img.width) // 2, (side - img.height) // 2))
        img = square
    max_side = min(256, max(img.width, img.height))
    sizes = [s for s in ICO_SIZES if s <= max_side]
    if not sizes:
        sizes = [max_side]
    frames_data = []
    for s in sizes:
        frame = img if img.width == s and img.height == s else img.resize((s, s), resample)
        buf = io.BytesIO()
        frame.save(buf, format='PNG', optimize=True)
        frames_data.append((s, buf.getvalue()))
    count = len(frames_data)
    header = struct.pack('<HHH', 0, 1, count)
    entries = bytearray()
    offset = 6 + count * 16
    for s, data in frames_data:
        dim = 0 if s == 256 else s
        entries.extend(struct.pack('<BBBBHHII', dim, dim, 0, 0, 1, 32, len(data), offset))
        offset += len(data)
    out = bytearray(header)
    out.extend(entries)
    for _, data in frames_data:
        out.extend(data)
    _atomic_write_bytes(path, bytes(out))


def process_image(src_path, dst_path, compress_quality = 100, resize_params = None, color_depth = None, strip_metadata = True):
    tmp_path = None
    try:
        resample = getattr(Image, 'Resampling', Image).LANCZOS
        quantize_method = getattr(Image, 'Quantize', Image).FASTOCTREE
        src_ext = os.path.splitext(src_path)[1].lower()
        ext = os.path.splitext(dst_path)[1].lower()
        src_size = os.path.getsize(src_path)
        src_is_lossless = src_ext in ('.png', '.bmp', '.gif', '.tif', '.tiff') or (
            src_ext == '.webp' and _is_lossless_webp(src_path)
        )
        dst_dir = os.path.dirname(os.path.abspath(dst_path))
        fd, tmp_path = tempfile.mkstemp(dir=dst_dir, suffix=ext)
        os.close(fd)
        orientation = None
        with Image.open(src_path) as img:
            exif_bytes = None
            exif = img.getexif()
            orientation = exif.get(274)
            if not strip_metadata and len(exif) > 0:
                if 274 in exif:
                    exif[274] = 1
                exif_bytes = exif.tobytes()
            is_animated = getattr(img, 'is_animated', False) and getattr(img, 'n_frames', 1) > 1
            if is_animated and ext in ('.webp', '.gif'):
                frames = []
                durations = []
                for i in range(img.n_frames):
                    img.seek(i)
                    frame = img.copy()
                    frame = _apply_frame_transforms(frame, resize_params, color_depth, resample, quantize_method)
                    if ext == '.webp':
                        frame = _drop_opaque_alpha(frame, color_depth)
                        if frame.mode == '1':
                            frame = frame.convert('L')
                        elif frame.mode == 'P':
                            frame = frame.convert('RGBA' if 'transparency' in frame.info else 'RGB')
                    frames.append(frame)
                    durations.append(img.info.get('duration', 100))
                if ext == '.webp':
                    save_kwargs = {
                        'save_all': True,
                        'append_images': frames[1:],
                        'duration': durations,
                        'loop': img.info.get('loop', 0),
                        'method': 6,
                    }
                    if compress_quality == 100:
                        save_kwargs['lossless'] = True
                    else:
                        save_kwargs['quality'] = compress_quality
                    if exif_bytes is not None:
                        save_kwargs['exif'] = exif_bytes
                    frames[0].save(tmp_path, 'WEBP', **save_kwargs)
                else:
                    save_kwargs = {
                        'save_all': True,
                        'append_images': frames[1:],
                        'duration': durations,
                        'loop': img.info.get('loop', 0),
                    }
                    if 'disposal' in img.info:
                        save_kwargs['disposal'] = img.info['disposal']
                    frames[0].save(tmp_path, 'GIF', **save_kwargs)
            else:
                img = ImageOps.exif_transpose(img)
                img = _apply_frame_transforms(img, resize_params, color_depth, resample, quantize_method)
                if ext in ('.jpg', '.jpeg'):
                    if img.mode == '1':
                        img = img.convert('L')
                    elif img.mode not in ('RGB', 'L'):
                        img = _flatten_to_rgb(img)
                    save_kwargs = {'quality': compress_quality, 'optimize': True, 'progressive': True}
                    if exif_bytes is not None:
                        save_kwargs['exif'] = exif_bytes
                    img.save(tmp_path, 'JPEG', **save_kwargs)
                elif ext == '.png':
                    img = _drop_opaque_alpha(img, color_depth)
                    save_kwargs = {'optimize': True, 'compress_level': 9}
                    if exif_bytes is not None:
                        save_kwargs['exif'] = exif_bytes
                    if compress_quality != 100 and color_depth is None:
                        colors = max(2, min(256, int(compress_quality * 2.56)))
                        if img.mode not in ('1', 'L', 'P'):
                            q_src = img if img.mode in ('RGB', 'RGBA') else img.convert('RGBA' if 'A' in img.mode else 'RGB')
                            q_img = q_src.quantize(colors=colors, method=quantize_method)
                            q_img.save(tmp_path, 'PNG', **save_kwargs)
                            if os.path.getsize(tmp_path) >= src_size:
                                fd_alt, alt_tmp = tempfile.mkstemp(dir=dst_dir, suffix='.png')
                                os.close(fd_alt)
                                try:
                                    img.save(alt_tmp, 'PNG', **save_kwargs)
                                    if os.path.getsize(alt_tmp) < os.path.getsize(tmp_path):
                                        os.replace(alt_tmp, tmp_path)
                                    else:
                                        os.remove(alt_tmp)
                                except Exception:
                                    if os.path.exists(alt_tmp):
                                        os.remove(alt_tmp)
                        else:
                            img.save(tmp_path, 'PNG', **save_kwargs)
                    else:
                        img.save(tmp_path, 'PNG', **save_kwargs)
                elif ext == '.webp':
                    img = _drop_opaque_alpha(img, color_depth)
                    if img.mode == '1':
                        img = img.convert('L')
                    elif img.mode == 'P':
                        img = img.convert('RGBA' if 'transparency' in img.info else 'RGB')
                    save_kwargs = {'method': 6}
                    if compress_quality == 100:
                        save_kwargs['lossless'] = True
                    else:
                        save_kwargs['quality'] = compress_quality
                    if exif_bytes is not None:
                        save_kwargs['exif'] = exif_bytes
                    img.save(tmp_path, 'WEBP', **save_kwargs)
                    if compress_quality != 100 and (src_is_lossless or os.path.getsize(tmp_path) >= src_size):
                        lossy_size = os.path.getsize(tmp_path)
                        if lossy_size > src_size * 0.5 or resize_params is not None:
                            fd_alt, alt_tmp = tempfile.mkstemp(dir=dst_dir, suffix='.webp')
                            os.close(fd_alt)
                            try:
                                lossless_kwargs = {'lossless': True, 'quality': 75, 'method': 4}
                                if exif_bytes is not None:
                                    lossless_kwargs['exif'] = exif_bytes
                                img.save(alt_tmp, 'WEBP', **lossless_kwargs)
                                if os.path.getsize(alt_tmp) < lossy_size:
                                    os.replace(alt_tmp, tmp_path)
                                else:
                                    os.remove(alt_tmp)
                            except Exception:
                                if os.path.exists(alt_tmp):
                                    os.remove(alt_tmp)
                elif ext == '.ico':
                    save_ico(img, tmp_path, resample)
                elif ext == '.bmp':
                    if img.mode not in ('RGB', 'L', '1', 'P'):
                        img = _flatten_to_rgb(img)
                    img.save(tmp_path, 'BMP')
                elif ext in ('.tif', '.tiff'):
                    save_kwargs = {'compression': 'tiff_deflate'}
                    if exif_bytes is not None:
                        save_kwargs['exif'] = exif_bytes
                    img.save(tmp_path, 'TIFF', **save_kwargs)
                elif ext == '.gif':
                    img.save(tmp_path, 'GIF')
        same_format_only_compress = (
            src_ext == ext
            and resize_params is None
            and color_depth is None
            and compress_quality != 100
            and orientation not in (2, 3, 4, 5, 6, 7, 8)
        )
        if same_format_only_compress and os.path.exists(tmp_path):
            new_size = os.path.getsize(tmp_path)
            if new_size >= src_size or (strip_metadata and new_size > src_size * 0.85):
                fd_fb, fb_tmp = tempfile.mkstemp(dir=dst_dir, suffix=ext)
                os.close(fd_fb)
                try:
                    shutil.copyfile(src_path, fb_tmp)
                    if strip_metadata:
                        if ext in ('.jpg', '.jpeg'):
                            _strip_jpeg_lossless(fb_tmp)
                        elif ext == '.png':
                            _strip_png_lossless(fb_tmp)
                        elif ext == '.webp':
                            _strip_webp_lossless(fb_tmp)
                    if new_size >= os.path.getsize(fb_tmp):
                        os.replace(fb_tmp, tmp_path)
                    else:
                        os.remove(fb_tmp)
                except Exception:
                    if os.path.exists(fb_tmp):
                        os.remove(fb_tmp)
        os.replace(tmp_path, dst_path)
        return True
    except Exception as e:
        if tmp_path and os.path.exists(tmp_path):
            os.remove(tmp_path)
        print(f'Process image error {src_path}: {e}')
        return False
