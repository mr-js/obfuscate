import io
import os
import sys
import json
import gzip
import time
import struct
import tarfile
import zipfile
from datetime import datetime
from unittest.mock import patch
import pytest
from PIL import Image, ImageDraw, PngImagePlugin
from pypdf import PdfReader, PdfWriter
from mutagen.id3 import ID3, TIT2, TPE1

import obfuscate as app
from processors import (
    is_ffmpeg_available,
    print_ffmpeg_unavailable_notice,
    inspect_images,
    inspect_media,
    parse_resize,
    parse_target_format,
    parse_color_depth,
    parse_target_media_format,
    resolve_target_media_ext,
    parse_media_resolution,
    parse_media_bitrate,
    parse_datetime_input,
    format_timestamp_value,
    set_file_timestamps,
    media_transform_applies,
    build_ffmpeg_command,
    process_image,
    process_media,
    strip_image_metadata,
    strip_document_metadata,
    strip_media_metadata,
    strip_archive_metadata,
)


def _create_jpeg_with_exif(path, size = (200, 100), orientation = 1, quality = 90):
    img = Image.new('RGB', size, (120, 80, 200))
    exif = Image.Exif()
    exif[271] = 'SecretCamera'
    exif[315] = 'SecretAuthor'
    exif[274] = orientation
    img.save(path, 'JPEG', quality=quality, exif=exif.tobytes())


def _create_png_with_metadata(path, size = (120, 80)):
    img = Image.new('RGBA', size, (10, 200, 100, 180))
    pnginfo = PngImagePlugin.PngInfo()
    pnginfo.add_text('Author', 'SecretAuthor')
    pnginfo.add_text('Software', 'SecretTool')
    img.save(path, 'PNG', pnginfo=pnginfo)


def _create_webp_with_exif(path, size = (120, 80)):
    img = Image.new('RGB', size, (40, 160, 220))
    exif = Image.Exif()
    exif[271] = 'SecretPhone'
    img.save(path, 'WEBP', quality=85, exif=exif.tobytes())


def _create_ui_screenshot_image(size = (800, 600)):
    img = Image.new('RGBA', size, (255, 255, 255, 255))
    draw = ImageDraw.Draw(img)
    for y in range(0, size[1], 16):
        color = (240, 244, 248, 255) if (y // 16) % 2 == 0 else (255, 255, 255, 255)
        draw.rectangle([0, y, size[0], y + 15], fill=color)
        draw.line([0, y, size[0], y], fill=(30, 30, 30, 255), width=1)
    for x in range(0, size[0], 40):
        draw.line([x, 0, x, size[1]], fill=(40, 90, 180, 255), width=1)
    for y in range(4, size[1], 16):
        for x in range(4, size[0], 12):
            draw.rectangle([x, y, x + 5, y + 7], fill=(20, 20, 20, 255))
    return img


def _create_pdf_with_metadata(path):
    writer = PdfWriter()
    writer.add_blank_page(width=200, height=200)
    writer.add_metadata({
        '/Author': 'SecretAuthor',
        '/Creator': 'SecretCreator',
        '/Producer': 'SecretProducer',
        '/Title': 'SecretTitle',
        '/Subject': 'SecretSubject',
        '/Keywords': 'secret, private',
    })
    with open(path, 'wb') as f:
        writer.write(f)


def _create_ooxml_with_metadata(path):
    with zipfile.ZipFile(path, 'w', zipfile.ZIP_DEFLATED) as zf:
        zf.comment = b'Archive comment'
        zf.writestr('[Content_Types].xml', b'<Types/>')
        zf.writestr('word/document.xml', b'<w:document>Hello</w:document>')
        zf.writestr(
            'docProps/core.xml',
            b'<?xml version="1.0" encoding="UTF-8"?>'
            b'<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties" '
            b'xmlns:dc="http://purl.org/dc/elements/1.1/">'
            b'<dc:creator>SecretUser</dc:creator><dc:title>PrivateDoc</dc:title>'
            b'</cp:coreProperties>',
        )
        zf.writestr(
            'docProps/app.xml',
            b'<?xml version="1.0" encoding="UTF-8"?>'
            b'<Properties><Company>SecretCorp</Company></Properties>',
        )
        zf.writestr(
            'docProps/custom.xml',
            b'<?xml version="1.0" encoding="UTF-8"?>'
            b'<Properties><property name="SecretKey">TopSecret</property></Properties>',
        )


def _create_odf_with_metadata(path):
    with zipfile.ZipFile(path, 'w') as zf:
        zf.writestr('mimetype', b'application/vnd.oasis.opendocument.text', compress_type=zipfile.ZIP_STORED)
        zf.writestr('content.xml', b'<office:document-content>Body</office:document-content>', compress_type=zipfile.ZIP_DEFLATED)
        zf.writestr(
            'meta.xml',
            b'<?xml version="1.0" encoding="UTF-8"?>'
            b'<office:document-meta xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0">'
            b'<office:meta><dc:creator>SecretODFUser</dc:creator></office:meta>'
            b'</office:document-meta>',
            compress_type=zipfile.ZIP_DEFLATED,
        )


def _create_wav_with_info(path):
    fmt_chunk = b'fmt ' + struct.pack('<IHHIIHH', 16, 1, 1, 8000, 8000, 1, 8)
    info_payload = b'INFOINAM' + struct.pack('<I', 12) + b'SecretTrack\x00'
    list_chunk = b'LIST' + struct.pack('<I', len(info_payload)) + info_payload
    pcm_data = b'\x80' * 64
    data_chunk = b'data' + struct.pack('<I', len(pcm_data)) + pcm_data
    body = b'WAVE' + fmt_chunk + list_chunk + data_chunk
    with open(path, 'wb') as f:
        f.write(b'RIFF' + struct.pack('<I', len(body)) + body)


def _create_mp3_with_id3(path):
    mpeg_frame = b'\xff\xfb\x90\x00' + (b'\x00' * 413)
    with open(path, 'wb') as f:
        f.write(mpeg_frame * 2)
    tags = ID3()
    tags.add(TIT2(encoding=3, text='SecretTitle'))
    tags.add(TPE1(encoding=3, text='SecretArtist'))
    tags.save(path)


def test_jpeg_lossless_metadata_strip(tmp_path):
    jpg_path = tmp_path / 'photo.jpg'
    _create_jpeg_with_exif(jpg_path, size=(200, 100), orientation=1)
    assert strip_image_metadata(str(jpg_path)) is True
    with Image.open(jpg_path) as img:
        assert img.size == (200, 100)
        assert len(img.getexif()) == 0
    raw = jpg_path.read_bytes()
    assert b'SecretCamera' not in raw
    assert b'SecretAuthor' not in raw


def test_jpeg_orientation_transposed_on_strip(tmp_path):
    jpg_path = tmp_path / 'rotated.jpg'
    _create_jpeg_with_exif(jpg_path, size=(200, 100), orientation=6)
    assert strip_image_metadata(str(jpg_path)) is True
    with Image.open(jpg_path) as img:
        assert img.size == (100, 200)
        assert len(img.getexif()) == 0


def test_png_lossless_metadata_strip(tmp_path):
    png_path = tmp_path / 'graphic.png'
    _create_png_with_metadata(png_path)
    assert strip_image_metadata(str(png_path)) is True
    with Image.open(png_path) as img:
        assert img.size == (120, 80)
        assert 'Author' not in img.info
        assert 'Software' not in img.info
    raw = png_path.read_bytes()
    assert b'SecretAuthor' not in raw


def test_webp_lossless_metadata_strip(tmp_path):
    webp_path = tmp_path / 'pic.webp'
    _create_webp_with_exif(webp_path)
    assert strip_image_metadata(str(webp_path)) is True
    with Image.open(webp_path) as img:
        assert img.size == (120, 80)
        assert len(img.getexif()) == 0
    assert b'SecretPhone' not in webp_path.read_bytes()


def test_webp_screenshot_no_bloat_and_png_to_webp_picks_smaller(tmp_path):
    ui_img = _create_ui_screenshot_image()
    webp_path = tmp_path / 'ui.webp'
    exif = Image.Exif()
    exif[271] = 'SecretDevice'
    ui_img.save(webp_path, 'WEBP', lossless=True, quality=80, method=4, exif=exif.tobytes())
    orig_size = os.path.getsize(webp_path)

    assert process_image(str(webp_path), str(webp_path), compress_quality=85, strip_metadata=True) is True
    assert os.path.getsize(webp_path) <= orig_size
    assert b'SecretDevice' not in webp_path.read_bytes()

    png_path = tmp_path / 'ui.png'
    converted_webp = tmp_path / 'ui_converted.webp'
    ui_img.save(png_path, 'PNG', optimize=True)
    lossy_only = tmp_path / 'ui_lossy_only.webp'
    ui_img.convert('RGB').save(lossy_only, 'WEBP', quality=85, method=6)
    assert process_image(str(png_path), str(converted_webp), compress_quality=85, strip_metadata=True) is True
    assert os.path.getsize(converted_webp) < os.path.getsize(lossy_only)


def test_jpeg_and_png_no_bloat_on_recompression(tmp_path):
    ui_img = _create_ui_screenshot_image(size=(400, 300)).convert('RGB')
    jpg_path = tmp_path / 'lowq.jpg'
    exif = Image.Exif()
    exif[271] = 'SecretCam'
    ui_img.save(jpg_path, 'JPEG', quality=40, optimize=True, exif=exif.tobytes())
    orig_jpg_size = os.path.getsize(jpg_path)

    assert process_image(str(jpg_path), str(jpg_path), compress_quality=85, strip_metadata=True) is True
    assert os.path.getsize(jpg_path) <= orig_jpg_size
    assert b'SecretCam' not in jpg_path.read_bytes()

    indexed_png = tmp_path / 'indexed.png'
    ui_img.quantize(colors=16).save(indexed_png, 'PNG', optimize=True, compress_level=9)
    orig_png_size = os.path.getsize(indexed_png)
    assert process_image(str(indexed_png), str(indexed_png), compress_quality=85, strip_metadata=True) is True
    assert os.path.getsize(indexed_png) <= orig_png_size


def test_transparent_png_to_jpeg_uses_white_background(tmp_path):
    src = tmp_path / 'alpha.png'
    dst = tmp_path / 'alpha.jpg'
    Image.new('RGBA', (32, 32), (0, 0, 0, 0)).save(src, 'PNG')
    assert process_image(str(src), str(dst), compress_quality=90) is True
    with Image.open(dst) as img:
        assert img.mode == 'RGB'
        r, g, b = img.getpixel((16, 16))
        assert (r, g, b) == (255, 255, 255)


def test_animated_webp_preserved_on_process(tmp_path):
    anim_path = tmp_path / 'anim.webp'
    f1 = Image.new('RGB', (64, 64), (255, 0, 0))
    f2 = Image.new('RGB', (64, 64), (0, 255, 0))
    f1.save(anim_path, 'WEBP', save_all=True, append_images=[f2], duration=[100, 100], loop=0)
    out_path = tmp_path / 'anim_resized.webp'
    assert process_image(str(anim_path), str(out_path), compress_quality=80, resize_params=parse_resize('32')) is True
    with Image.open(out_path) as img:
        assert getattr(img, 'n_frames', 1) == 2
        assert img.size == (32, 32)


def test_ico_multiresolution_largest_first(tmp_path):
    src_path = tmp_path / 'logo.png'
    dst_path = tmp_path / 'logo.ico'
    Image.new('RGBA', (512, 256), (255, 0, 0, 255)).save(src_path, 'PNG')
    assert process_image(str(src_path), str(dst_path)) is True
    with open(dst_path, 'rb') as f:
        header = f.read(6)
        _, ico_type, count = struct.unpack('<HHH', header)
        assert ico_type == 1
        assert count == 7
        first_entry = f.read(16)
        w, h = struct.unpack('<BB', first_entry[:2])
        assert (w, h) == (0, 0)
    with Image.open(dst_path) as ico_img:
        assert ico_img.size == (256, 256)
        sizes = sorted({s[0] for s in ico_img.info['sizes']}, reverse=True)
        assert sizes == [256, 128, 64, 48, 32, 24, 16]


def test_resize_width_exact_and_percent(tmp_path):
    src = tmp_path / 'wide.png'
    Image.new('RGB', (2000, 1000), (0, 128, 255)).save(src, 'PNG')
    dst_width = tmp_path / 'w1024.png'
    assert process_image(str(src), str(dst_width), resize_params=parse_resize('1')) is True
    with Image.open(dst_width) as img:
        assert img.size == (1024, 512)
    dst_no_upscale = tmp_path / 'w3840.png'
    assert process_image(str(src), str(dst_no_upscale), resize_params=parse_resize('9')) is True
    with Image.open(dst_no_upscale) as img:
        assert img.size == (2000, 1000)
    dst_percent = tmp_path / 'p50.png'
    assert process_image(str(src), str(dst_percent), resize_params=parse_resize('50%')) is True
    with Image.open(dst_percent) as img:
        assert img.size == (1000, 500)
    dst_exact = tmp_path / 'exact.png'
    assert process_image(str(src), str(dst_exact), resize_params=parse_resize('800x600')) is True
    with Image.open(dst_exact) as img:
        assert img.size == (800, 600)


def test_color_depth_conversions(tmp_path):
    src = tmp_path / 'color.png'
    Image.new('RGBA', (50, 50), (100, 150, 200, 255)).save(src, 'PNG')
    for depth_key, expected_mode in (('24', 'RGB'), ('gray', 'L'), ('1', '1'), ('8', 'P'), ('32', 'RGBA')):
        dst = tmp_path / f'out_{depth_key}.png'
        assert process_image(str(src), str(dst), color_depth=parse_color_depth(depth_key)) is True
        with Image.open(dst) as img:
            assert img.mode == expected_mode


def test_pdf_metadata_strip(tmp_path):
    pdf_path = tmp_path / 'sample.pdf'
    _create_pdf_with_metadata(pdf_path)
    assert strip_document_metadata(str(pdf_path)) is True
    reader = PdfReader(pdf_path)
    assert len(reader.pages) == 1
    meta = reader.metadata
    if meta:
        for key in ('/Author', '/Creator', '/Producer', '/Title', '/Subject', '/Keywords'):
            assert not meta.get(key)


@pytest.mark.parametrize('ext', ['.docx', '.xlsx', '.pptx'])
def test_ooxml_metadata_strip(tmp_path, ext):
    doc_path = tmp_path / f'file{ext}'
    _create_ooxml_with_metadata(doc_path)
    assert strip_document_metadata(str(doc_path)) is True
    with zipfile.ZipFile(doc_path, 'r') as zf:
        assert zf.comment == b''
        assert b'SecretUser' not in zf.read('docProps/core.xml')
        assert b'SecretCorp' not in zf.read('docProps/app.xml')
        assert b'TopSecret' not in zf.read('docProps/custom.xml')
        assert zf.read('word/document.xml') == b'<w:document>Hello</w:document>'
        for info in zf.infolist():
            assert info.date_time == (1980, 1, 1, 0, 0, 0)


def test_odf_metadata_strip(tmp_path):
    odt_path = tmp_path / 'doc.odt'
    _create_odf_with_metadata(odt_path)
    assert strip_document_metadata(str(odt_path)) is True
    with zipfile.ZipFile(odt_path, 'r') as zf:
        infos = zf.infolist()
        assert infos[0].filename == 'mimetype'
        assert infos[0].compress_type == zipfile.ZIP_STORED
        assert b'SecretODFUser' not in zf.read('meta.xml')
        assert b'Body' in zf.read('content.xml')


def test_rtf_svg_html_metadata_strip(tmp_path):
    rtf_path = tmp_path / 'note.rtf'
    rtf_path.write_text(r'{\rtf1\ansi{\info{\author SecretUser}{\title Private}}Hello world!}', encoding='latin-1')
    assert strip_document_metadata(str(rtf_path)) is True
    rtf_text = rtf_path.read_text(encoding='latin-1')
    assert 'SecretUser' not in rtf_text
    assert 'Hello world!' in rtf_text

    svg_path = tmp_path / 'icon.svg'
    svg_path.write_text(
        '<?xml version="1.0"?>'
        '<svg xmlns="http://www.w3.org/2000/svg" xmlns:inkscape="http://www.inkscape.org/namespaces/inkscape" inkscape:version="1.3">'
        '<!-- secret comment --><metadata>SecretAuthor</metadata><title>Secret</title><rect width="10" height="10"/>'
        '</svg>',
        encoding='utf-8',
    )
    assert strip_document_metadata(str(svg_path)) is True
    svg_text = svg_path.read_text(encoding='utf-8')
    assert 'SecretAuthor' not in svg_text
    assert 'secret comment' not in svg_text
    assert 'rect' in svg_text

    html_path = tmp_path / 'page.html'
    html_path.write_text(
        '<html><head><meta name="author" content="SecretUser"><!-- secret --></head><body>Hi</body></html>',
        encoding='utf-8',
    )
    assert strip_document_metadata(str(html_path)) is True
    html_text = html_path.read_text(encoding='utf-8')
    assert 'SecretUser' not in html_text
    assert 'secret' not in html_text
    assert '<body>Hi</body>' in html_text


def test_audio_wav_and_mp3_metadata_strip(tmp_path):
    wav_path = tmp_path / 'sound.wav'
    _create_wav_with_info(wav_path)
    assert strip_media_metadata(str(wav_path)) is True
    wav_bytes = wav_path.read_bytes()
    assert b'SecretTrack' not in wav_bytes
    assert b'LIST' not in wav_bytes
    assert b'data' in wav_bytes

    mp3_path = tmp_path / 'track.mp3'
    _create_mp3_with_id3(mp3_path)
    assert strip_media_metadata(str(mp3_path)) is True
    mp3_bytes = mp3_path.read_bytes()
    assert b'SecretTitle' not in mp3_bytes
    assert b'SecretArtist' not in mp3_bytes


def test_video_ffmpeg_invocation_mocked(tmp_path):
    mkv_path = tmp_path / 'clip.mkv'
    mkv_path.write_bytes(b'dummy-video-bytes')

    def fake_run(cmd, capture_output, text):
        out_path = cmd[-1]
        with open(out_path, 'wb') as f:
            f.write(b'cleaned-video-bytes')

        class Result:
            returncode = 0
            stderr = ''

        return Result()

    with patch('processors.media.shutil.which', return_value='/usr/bin/ffmpeg'), patch(
        'processors.media.subprocess.run', side_effect=fake_run
    ):
        assert strip_media_metadata(str(mkv_path)) is True
    assert mkv_path.read_bytes() == b'cleaned-video-bytes'


def test_media_no_bloat_keeps_original_and_strips_metadata(tmp_path):
    mp3_path = tmp_path / 'track.mp3'
    _create_mp3_with_id3(mp3_path)
    orig_size = os.path.getsize(mp3_path)

    def fake_bloated_ffmpeg(cmd, capture_output, text):
        with open(cmd[-1], 'wb') as f:
            f.write(b'X' * (orig_size + 5000))

        class Result:
            returncode = 0
            stderr = ''

        return Result()

    with patch('processors.media.shutil.which', return_value='/usr/bin/ffmpeg'), patch(
        'processors.media.subprocess.run', side_effect=fake_bloated_ffmpeg
    ):
        assert process_media(str(mp3_path), str(mp3_path), compress_quality=85, strip_metadata=True) is True
    assert os.path.getsize(mp3_path) <= orig_size
    assert b'SecretTitle' not in mp3_path.read_bytes()


def test_ffmpeg_startup_check_and_notice(capsys):
    with patch('processors.media.shutil.which', return_value=None):
        assert is_ffmpeg_available() is False
        print_ffmpeg_unavailable_notice()
    out = capsys.readouterr().out
    assert 'Using media tools is not available' in out
    assert 'winget install Gyan.FFmpeg' in out
    assert 'PATH' in out


def test_timestamp_parser_and_formatter():
    assert parse_datetime_input('') is None
    assert parse_datetime_input('   ') is None
    assert parse_datetime_input('2024.06.15 14:20:30') == datetime(2024, 6, 15, 14, 20, 30)
    assert parse_datetime_input('2024.06.15 14:20') == datetime(2024, 6, 15, 14, 20, 0)
    assert parse_datetime_input('2024.06.15') == datetime(2024, 6, 15, 0, 0, 0)
    now_parsed = parse_datetime_input('+')
    assert isinstance(now_parsed, datetime)
    assert abs(now_parsed.timestamp() - time.time()) < 5
    assert parse_datetime_input('not-a-date') is None
    assert format_timestamp_value(None) == 'None'
    assert format_timestamp_value(datetime(2024, 6, 15, 14, 20, 30)) == '2024.06.15 14:20:30'


def test_set_file_timestamps_native(tmp_path):
    file_path = tmp_path / 'sample.txt'
    file_path.write_text('hello', encoding='utf-8')
    target_edit = datetime(2024, 5, 10, 11, 22, 33)
    target_create = datetime(2022, 1, 20, 8, 15, 45)
    assert set_file_timestamps(str(file_path), edit_time=target_edit, creation_time=target_create) is True
    st = os.stat(file_path)
    assert st.st_mtime == pytest.approx(target_edit.timestamp(), abs=2)
    if sys.platform == 'win32':
        assert st.st_ctime == pytest.approx(target_create.timestamp(), abs=2)
    elif sys.platform == 'darwin' and hasattr(st, 'st_birthtime'):
        assert st.st_birthtime == pytest.approx(target_create.timestamp(), abs=2)


def test_set_file_timestamps_edit_only_and_create_only(tmp_path):
    file_path = tmp_path / 'partial.txt'
    file_path.write_text('data', encoding='utf-8')
    t1 = datetime(2023, 8, 1, 10, 0, 0)
    t2 = datetime(2021, 2, 3, 4, 5, 6)
    assert set_file_timestamps(str(file_path), edit_time=t1, creation_time=None) is True
    assert os.stat(file_path).st_mtime == pytest.approx(t1.timestamp(), abs=2)
    assert set_file_timestamps(str(file_path), edit_time=None, creation_time=t2) is True
    st = os.stat(file_path)
    assert st.st_mtime == pytest.approx(t1.timestamp(), abs=2)
    if sys.platform == 'win32':
        assert st.st_ctime == pytest.approx(t2.timestamp(), abs=2)
    assert set_file_timestamps(str(file_path), edit_time=None, creation_time=None) is False


def test_set_file_timestamps_macos_and_linux_branches(tmp_path):
    file_path = tmp_path / 'cross.txt'
    file_path.write_text('cross-os', encoding='utf-8')
    edit_dt = datetime(2024, 3, 4, 5, 6, 7)
    create_dt = datetime(2020, 7, 8, 9, 10, 11)

    with patch('processors.timestamps.sys.platform', 'darwin'), patch(
        'processors.timestamps._set_macos_creation_time', return_value=True
    ) as mock_mac:
        assert set_file_timestamps(str(file_path), edit_time=edit_dt, creation_time=create_dt) is True
        mock_mac.assert_called_once()
        assert os.stat(file_path).st_mtime == pytest.approx(edit_dt.timestamp(), abs=2)

    with patch('processors.timestamps.sys.platform', 'linux'), patch(
        'processors.timestamps._LINUX_CRTIME_WARNED', False
    ), patch('processors.timestamps._reset_posix_birthtime_to_now', return_value=True) as mock_reset:
        assert set_file_timestamps(str(file_path), edit_time=edit_dt, creation_time=datetime.now()) is True
        mock_reset.assert_called_once()
        assert os.stat(file_path).st_mtime == pytest.approx(edit_dt.timestamp(), abs=2)


def test_obfuscate_applies_timestamps_after_metadata_strip(tmp_path):
    jpg_path = tmp_path / 'pic.jpg'
    _create_jpeg_with_exif(jpg_path)
    target_edit = datetime(2024, 9, 1, 16, 0, 0)
    target_create = datetime(2023, 4, 2, 12, 0, 0)
    app.obfuscate(
        str(tmp_path),
        obfuscate_filenames=False,
        strip_metadata=True,
        write_changes=True,
        edit_time=target_edit,
        creation_time=target_create,
    )
    assert b'SecretCamera' not in jpg_path.read_bytes()
    st = os.stat(jpg_path)
    assert st.st_mtime == pytest.approx(target_edit.timestamp(), abs=2)
    if sys.platform == 'win32':
        assert st.st_ctime == pytest.approx(target_create.timestamp(), abs=2)


def test_interactive_flow_preview_then_backup_then_confirm(tmp_path, capsys):
    work_dir = tmp_path / 'demo'
    work_dir.mkdir()
    _create_jpeg_with_exif(work_dir / 'photo.jpg')
    (work_dir / 'clip.mp4').write_bytes(b'fake-mp4')

    inputs = iter([
        str(work_dir),
        'n',
        '',
        '',
        'y',
        '',
        '',
        '',
        '',
        'y',
        '',
        'y',
    ])
    with patch('builtins.input', side_effect=inputs), patch('processors.media.shutil.which', return_value=None):
        app.run_interactive_cycle()

    out = capsys.readouterr().out
    assert 'Using media tools is not available' in out
    assert 'Backup created:' in out
    assert 'create_backup=True' in out
    preview_idx = out.index('photo.jpg => photo.jpg')
    backup_idx = out.index('Backup created:')
    assert preview_idx < backup_idx
    assert b'SecretCamera' not in (work_dir / 'photo.jpg').read_bytes()


def test_interactive_flow_custom_timestamps(tmp_path, capsys):
    work_dir = tmp_path / 'ts_demo'
    work_dir.mkdir()
    _create_jpeg_with_exif(work_dir / 'photo.jpg')

    inputs = iter([
        str(work_dir),
        'n',
        '',
        'y',
        '2024.06.15 14:20:30',
        '2023.03.10 09:05:00',
        '',
        '',
        'n',
        'y',
    ])
    with patch('builtins.input', side_effect=inputs), patch('processors.media.shutil.which', return_value='/usr/bin/ffmpeg'):
        app.run_interactive_cycle()

    out = capsys.readouterr().out
    assert 'edit_time=2024.06.15 14:20:30' in out
    assert 'creation_time=2023.03.10 09:05:00' in out
    st = os.stat(work_dir / 'photo.jpg')
    assert st.st_mtime == pytest.approx(datetime(2024, 6, 15, 14, 20, 30).timestamp(), abs=2)
    if sys.platform == 'win32':
        assert st.st_ctime == pytest.approx(datetime(2023, 3, 10, 9, 5, 0).timestamp(), abs=2)


def test_interactive_flow_default_skips_preview_and_cancels_write(tmp_path, capsys):
    work_dir = tmp_path / 'cancel_demo'
    work_dir.mkdir()
    _create_jpeg_with_exif(work_dir / 'photo.jpg')

    inputs = iter([
        str(work_dir),
        'n',
        '',
        '',
        '',
        '',
        '',
        '',
    ])
    with patch('builtins.input', side_effect=inputs), patch('processors.media.shutil.which', return_value='/usr/bin/ffmpeg'):
        app.run_interactive_cycle()

    out = capsys.readouterr().out
    assert 'photo.jpg => photo.jpg' not in out
    assert 'Backup created:' not in out
    assert 'Operation cancelled. No changes were written.' in out
    assert b'SecretCamera' in (work_dir / 'photo.jpg').read_bytes()


def test_media_parsers():
    assert parse_target_media_format('mp4') == {'video': '.mp4', 'audio': None}
    assert parse_target_media_format('.WEBM') == {'video': '.webm', 'audio': None}
    assert parse_target_media_format('mp3') == {'video': '.mp3', 'audio': '.mp3'}
    assert parse_target_media_format('mp4/mp3') == {'video': '.mp4', 'audio': '.mp3'}
    assert parse_target_media_format('mp4|mp3') == {'video': '.mp4', 'audio': '.mp3'}
    assert parse_target_media_format('mp4/-') == {'video': '.mp4', 'audio': None}
    assert parse_target_media_format('-/opus') == {'video': None, 'audio': '.opus'}
    assert parse_target_media_format('mp3/flac') == {'video': '.mp3', 'audio': '.flac'}
    assert parse_target_media_format('mp4/mkv') is None
    assert parse_target_media_format('-/-') is None
    assert parse_target_media_format('invalid') is None
    assert parse_target_media_format('') is None

    assert resolve_target_media_ext('clip.avi', {'video': '.mp4', 'audio': '.mp3'}) == '.mp4'
    assert resolve_target_media_ext('song.wav', {'video': '.mp4', 'audio': '.mp3'}) == '.mp3'
    assert resolve_target_media_ext('clip.avi', {'video': '.mp3', 'audio': '.mp3'}) == '.mp3'
    assert resolve_target_media_ext('song.wav', {'video': '.mp4', 'audio': None}) is None
    assert resolve_target_media_ext('clip.avi', '.mp4') == '.mp4'

    assert parse_media_resolution('3') == ('width', 1280)
    assert parse_media_resolution('720p') == ('height', 720)
    assert parse_media_resolution('1280x720') == ('exact', (1280, 720))
    assert parse_media_resolution('50%') == ('percent', 0.5)
    assert parse_media_resolution('1600', allow_presets=False) == ('width', 1600)
    assert parse_media_resolution('bad') is None

    br_single = parse_media_bitrate('2.5M')
    assert br_single == {'video': '2500k', 'video_bps': 2500000, 'audio': '2500k', 'audio_bps': 2500000, 'single': True}
    br_pair = parse_media_bitrate('2M/128k')
    assert br_pair == {'video': '2000k', 'video_bps': 2000000, 'audio': '128k', 'audio_bps': 128000, 'single': False}
    br_audio_only = parse_media_bitrate('-/192k')
    assert br_audio_only == {'video': None, 'video_bps': None, 'audio': '192k', 'audio_bps': 192000, 'single': False}
    assert parse_media_bitrate('invalid') is None


def test_inspect_media_mocked_ffprobe_and_mutagen(tmp_path):
    (tmp_path / 'video.mp4').write_bytes(b'fake-mp4')
    _create_mp3_with_id3(tmp_path / 'song.mp3')

    def fake_ffprobe(cmd, capture_output, text):
        target = cmd[-1]

        class Result:
            returncode = 0
            stdout = ''

        if target.endswith('.mp4'):
            Result.stdout = json.dumps({
                'streams': [
                    {'codec_type': 'video', 'width': 1920, 'height': 1080, 'bit_rate': '4500000'},
                    {'codec_type': 'audio', 'bit_rate': '128000'},
                ],
                'format': {'bit_rate': '4628000'},
            })
        else:
            Result.stdout = json.dumps({
                'streams': [{'codec_type': 'audio', 'bit_rate': '128000'}],
                'format': {'bit_rate': '128000'},
            })
        return Result()

    with patch('processors.media.shutil.which', return_value='/usr/bin/ffprobe'), patch(
        'processors.media.subprocess.run', side_effect=fake_ffprobe
    ):
        resolutions, v_br, a_br, v_fmt, a_fmt = inspect_media(str(tmp_path))
    assert v_fmt['mp4'] == 1
    assert a_fmt['mp3'] == 1
    assert resolutions['1920x1080'] == 1
    assert v_br['4.5M'] == 1
    assert a_br['128k'] == 2


def test_build_ffmpeg_command_and_process_media(tmp_path):
    cmd_video = build_ffmpeg_command(
        'ffmpeg',
        'in.mov',
        'out.mp4',
        '.mp4',
        compress_quality=75,
        resize_params=parse_media_resolution('3'),
        bitrate_params=parse_media_bitrate('2M/128k'),
        strip_metadata=True,
    )
    assert '-c:v' in cmd_video and 'libx264' in cmd_video
    assert '-vf' in cmd_video and "scale=w='trunc(min(iw,1280)/2)*2':h=-2" in cmd_video
    assert '-b:v' in cmd_video and '2000k' in cmd_video
    assert '-b:a' in cmd_video and '128k' in cmd_video
    assert '-map_metadata' in cmd_video and '-1' in cmd_video
    assert '-movflags' in cmd_video and '+faststart' in cmd_video

    cmd_webm = build_ffmpeg_command('ffmpeg', 'in.mp4', 'out.webm', '.webm', compress_quality=75)
    assert 'libvpx-vp9' in cmd_webm
    assert '-row-mt' in cmd_webm and '-cpu-used' in cmd_webm

    cmd_audio_extract = build_ffmpeg_command(
        'ffmpeg',
        'clip.mp4',
        'clip.mp3',
        '.mp3',
        compress_quality=100,
        bitrate_params=parse_media_bitrate('500k'),
        strip_metadata=True,
    )
    assert '-vn' in cmd_audio_extract
    assert 'libmp3lame' in cmd_audio_extract
    assert '320k' in cmd_audio_extract

    cmd_audio_only_br_on_video = build_ffmpeg_command(
        'ffmpeg',
        'clip.mp4',
        'clip.mp4',
        '.mp4',
        compress_quality=100,
        bitrate_params=parse_media_bitrate('-/128k'),
        strip_metadata=False,
    )
    assert cmd_audio_only_br_on_video[cmd_audio_only_br_on_video.index('-c:v') + 1] == 'copy'
    assert '-b:a' in cmd_audio_only_br_on_video and '128k' in cmd_audio_only_br_on_video
    assert cmd_audio_only_br_on_video[cmd_audio_only_br_on_video.index('-map_metadata') + 1] == '0'

    src_vid = tmp_path / 'clip.avi'
    dst_vid = tmp_path / 'clip.mp4'
    src_vid.write_bytes(b'raw-avi')

    def fake_ffmpeg(cmd, capture_output, text):
        with open(cmd[-1], 'wb') as f:
            f.write(b'encoded-mp4')

        class Result:
            returncode = 0
            stderr = ''

        return Result()

    with patch('processors.media.shutil.which', return_value='/usr/bin/ffmpeg'), patch(
        'processors.media.subprocess.run', side_effect=fake_ffmpeg
    ):
        assert process_media(str(src_vid), str(dst_vid), compress_quality=75) is True
    assert dst_vid.read_bytes() == b'encoded-mp4'


def test_media_obfuscate_conversion_and_collisions(tmp_path):
    (tmp_path / 'clip.avi').write_bytes(b'raw-avi')
    (tmp_path / 'clip.mov').write_bytes(b'raw-mov')
    _create_mp3_with_id3(tmp_path / 'song.mp3')

    assert media_transform_applies(str(tmp_path / 'song.mp3'), target_media_format='.mp4') is False
    assert media_transform_applies(str(tmp_path / 'clip.avi'), target_media_format='.mp4') is True
    assert media_transform_applies(str(tmp_path / 'song.mp3'), resize_params=('width', 1280)) is False

    def fake_ffmpeg(cmd, capture_output, text):
        with open(cmd[-1], 'wb') as f:
            f.write(b'encoded-mp4-bytes')

        class Result:
            returncode = 0
            stderr = ''

        return Result()

    with patch('processors.media.shutil.which', return_value='/usr/bin/ffmpeg'), patch(
        'processors.media.subprocess.run', side_effect=fake_ffmpeg
    ):
        app.obfuscate(
            str(tmp_path),
            obfuscate_filenames=False,
            strip_metadata=True,
            write_changes=True,
            target_media_format=parse_target_media_format('mp4'),
            media_quality=100,
            media_resolution=parse_media_resolution('3'),
        )
    files = sorted(os.listdir(tmp_path))
    assert files == ['clip.mp4', 'clip_1.mp4', 'song.mp3']
    assert b'SecretTitle' not in (tmp_path / 'song.mp3').read_bytes()


def test_media_pair_format_and_single_audio_extract(tmp_path):
    pair_dir = tmp_path / 'pair'
    pair_dir.mkdir()
    (pair_dir / 'movie.mkv').write_bytes(b'raw-mkv')
    _create_wav_with_info(pair_dir / 'sound.wav')
    _create_mp3_with_id3(pair_dir / 'already.mp3')

    ffmpeg_calls = []

    def fake_ffmpeg(cmd, capture_output, text):
        ffmpeg_calls.append(cmd)
        with open(cmd[-1], 'wb') as f:
            f.write(b'encoded-output')

        class Result:
            returncode = 0
            stderr = ''

        return Result()

    with patch('processors.media.shutil.which', return_value='/usr/bin/ffmpeg'), patch(
        'processors.media.subprocess.run', side_effect=fake_ffmpeg
    ):
        app.obfuscate(
            str(pair_dir),
            obfuscate_filenames=False,
            strip_metadata=True,
            write_changes=True,
            target_media_format=parse_target_media_format('mp4/mp3'),
        )
    assert sorted(os.listdir(pair_dir)) == ['already.mp3', 'movie.mp4', 'sound.mp3']
    assert len(ffmpeg_calls) == 2
    assert b'SecretTitle' not in (pair_dir / 'already.mp3').read_bytes()

    audio_all_dir = tmp_path / 'audio_all'
    audio_all_dir.mkdir()
    (audio_all_dir / 'clip.mp4').write_bytes(b'raw-mp4')
    _create_wav_with_info(audio_all_dir / 'voice.wav')

    with patch('processors.media.shutil.which', return_value='/usr/bin/ffmpeg'), patch(
        'processors.media.subprocess.run', side_effect=fake_ffmpeg
    ):
        app.obfuscate(
            str(audio_all_dir),
            obfuscate_filenames=False,
            strip_metadata=True,
            write_changes=True,
            target_media_format=parse_target_media_format('mp3'),
        )
    assert sorted(os.listdir(audio_all_dir)) == ['clip.mp3', 'voice.mp3']


def test_archives_zip_gzip_tar_metadata_strip(tmp_path):
    zip_path = tmp_path / 'bundle.zip'
    with zipfile.ZipFile(zip_path, 'w') as zf:
        zf.comment = b'SecretArchiveComment'
        info = zipfile.ZipInfo('hello.txt', date_time=(2025, 5, 10, 12, 30, 0))
        info.comment = b'SecretEntryComment'
        zf.writestr(info, b'hello payload')
    assert strip_archive_metadata(str(zip_path)) is True
    with zipfile.ZipFile(zip_path, 'r') as zf:
        assert zf.comment == b''
        entry = zf.getinfo('hello.txt')
        assert entry.date_time == (1980, 1, 1, 0, 0, 0)
        assert entry.comment == b''
        assert zf.read('hello.txt') == b'hello payload'

    gz_path = tmp_path / 'data.txt.gz'
    with open(gz_path, 'wb') as raw_f:
        with gzip.GzipFile(filename='secret_original_name.txt', mode='wb', fileobj=raw_f, mtime=1700000000) as gzf:
            gzf.write(b'compressed secret payload')
    assert b'secret_original_name.txt' in gz_path.read_bytes()
    assert strip_archive_metadata(str(gz_path)) is True
    cleaned_gz = gz_path.read_bytes()
    assert b'secret_original_name.txt' not in cleaned_gz
    assert struct.unpack('<I', cleaned_gz[4:8])[0] == 0
    assert gzip.decompress(cleaned_gz) == b'compressed secret payload'

    tar_path = tmp_path / 'pack.tar.gz'
    with tarfile.open(tar_path, 'w:gz') as tf:
        payload = b'tar payload'
        ti = tarfile.TarInfo('file.txt')
        ti.size = len(payload)
        ti.uid = 1000
        ti.gid = 1000
        ti.uname = 'secretuser'
        ti.gname = 'secretgroup'
        ti.mtime = 1700000000
        tf.addfile(ti, io.BytesIO(payload))
    assert strip_archive_metadata(str(tar_path)) is True
    with tarfile.open(tar_path, 'r:gz') as tf:
        member = tf.getmembers()[0]
        assert member.uid == 0
        assert member.gid == 0
        assert member.uname == ''
        assert member.gname == ''
        assert member.mtime == 0
        assert tf.extractfile(member).read() == b'tar payload'


def test_backup_duplicates_and_obfuscate_end_to_end(tmp_path):
    work_dir = tmp_path / 'my_folder'
    sub_dir = work_dir / 'nested'
    empty_dir = work_dir / 'empty_sub'
    sub_dir.mkdir(parents=True)
    empty_dir.mkdir()

    _create_jpeg_with_exif(work_dir / 'photo1.JPG')
    _create_pdf_with_metadata(sub_dir / 'report.pdf')
    (sub_dir / 'dup1.txt').write_bytes(b'same-content')
    (work_dir / 'dup2.txt').write_bytes(b'same-content')

    assert app.check_dublicates(str(work_dir)) == 1

    backup_path = app.create_zip_backup(str(work_dir))
    assert os.path.exists(backup_path)
    assert os.path.dirname(backup_path) == str(tmp_path)
    assert os.path.basename(backup_path).startswith('my_folder_Backup_')
    with zipfile.ZipFile(backup_path, 'r') as zf:
        names = zf.namelist()
        assert any(n.endswith('photo1.JPG') for n in names)
        assert any(n.endswith('report.pdf') for n in names)
        assert any('empty_sub' in n for n in names)

    resolutions, depths, formats = inspect_images(str(work_dir))
    assert formats['jpg'] == 1
    assert resolutions['200x100'] == 1

    app.obfuscate(
        str(work_dir),
        obfuscate_filenames=False,
        save_order=True,
        compress_quality=100,
        resize_params=None,
        color_depth=None,
        target_format=None,
        strip_metadata=True,
        write_changes=True,
    )
    assert b'SecretCamera' not in (work_dir / 'photo1.JPG').read_bytes()
    pdf_meta = PdfReader(sub_dir / 'report.pdf').metadata
    if pdf_meta:
        assert not pdf_meta.get('/Author')


def test_format_conversion_collision_resolution(tmp_path):
    Image.new('RGB', (60, 60), (255, 0, 0)).save(tmp_path / 'same.png', 'PNG')
    Image.new('RGB', (60, 60), (0, 255, 0)).save(tmp_path / 'same.jpg', 'JPEG')
    app.obfuscate(
        str(tmp_path),
        obfuscate_filenames=False,
        target_format=parse_target_format('webp'),
        strip_metadata=True,
        write_changes=True,
    )
    webp_files = sorted(f for f in os.listdir(tmp_path) if f.endswith('.webp'))
    assert webp_files == ['same.webp', 'same_1.webp']
