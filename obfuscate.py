import os
import random
import string
import hashlib
import zipfile
from datetime import datetime
from tqdm import tqdm
from processors import (
    SUPPORTED_IMAGE_EXTENSIONS,
    TARGET_AUDIO_FORMATS,
    is_ffmpeg_available,
    print_ffmpeg_unavailable_notice,
    inspect_images,
    inspect_media,
    parse_target_format,
    parse_resize,
    parse_color_depth,
    parse_target_media_format,
    resolve_target_media_ext,
    parse_media_resolution,
    parse_media_bitrate,
    parse_datetime_input,
    format_timestamp_value,
    set_file_timestamps,
    media_transform_applies,
    process_image,
    process_media,
    strip_image_metadata,
    is_image_file,
    is_media_file,
    is_metadata_supported,
    strip_metadata_for_file,
)


bits = 8


def format_size(size_bytes):
    if size_bytes < 1024:
        return f'{size_bytes}B'
    for unit, divisor in (('KB', 1024), ('MB', 1024 ** 2), ('GB', 1024 ** 3)):
        if size_bytes < divisor * 1024 or unit == 'GB':
            val = size_bytes / divisor
            text = f'{val:.1f}'.rstrip('0').rstrip('.')
            return f'{text}{unit}'
    return f'{size_bytes}B'


def format_counter(counter, limit = 5, empty_msg = 'none found'):
    if not counter:
        return empty_msg
    items = counter.most_common(limit)
    text = ', '.join(f'{k} ({v})' for k, v in items)
    remaining = len(counter) - len(items)
    if remaining > 0:
        text += f', +{remaining} more'
    return text


def create_zip_backup(path):
    abs_path = os.path.abspath(os.path.normpath(path))
    parent_dir = os.path.dirname(abs_path)
    folder_name = os.path.basename(abs_path)
    timestamp = datetime.now().strftime('%y%m%d_%H%M%S')
    backup_name = f'{folder_name}_Backup_{timestamp}.zip'
    backup_path = os.path.join(parent_dir, backup_name)
    entries = []
    for current_path, folders, files in os.walk(abs_path):
        if not files and not folders:
            entries.append((current_path, True))
        for file in files:
            full_file_path = os.path.join(current_path, file)
            if os.path.abspath(full_file_path) != os.path.abspath(backup_path):
                entries.append((full_file_path, False))
    with zipfile.ZipFile(backup_path, 'w', zipfile.ZIP_DEFLATED) as zf:
        for entry_path, is_empty_dir in tqdm(entries, desc='Creating backup', unit='item'):
            arcname = os.path.relpath(entry_path, parent_dir)
            if is_empty_dir:
                zf.writestr(arcname.rstrip(os.sep) + '/', '')
            else:
                zf.write(entry_path, arcname)
    print(f'Backup created: {backup_path}')
    return backup_path


def obfuscate(
    path,
    obfuscate_filenames = True,
    save_order = True,
    compress_quality = 100,
    resize_params = None,
    color_depth = None,
    target_format = None,
    strip_metadata = True,
    write_changes = False,
    media_quality = 100,
    media_resolution = None,
    media_bitrate = None,
    target_media_format = None,
    edit_time = None,
    creation_time = None,
):
    for current_path, folders, files in os.walk(path):
        files.sort(key=lambda f: int(''.join(filter(str.isdigit, f)) or -1))
        total = len(files)
        if total >= 10 ** bits:
            print('PASSED: low bits for a lot of files')
            continue
        else:
            print(f'{current_path} files total: {total}')
        existing_lower = {f.lower() for f in files}
        used_lower = set()
        targets = []
        for index, file in enumerate(files):
            base_name, orig_ext = os.path.splitext(file)
            orig_ext_lower = orig_ext.lower()
            is_supported_image = orig_ext_lower in SUPPORTED_IMAGE_EXTENSIONS
            resolved_media_ext = resolve_target_media_ext(file, target_media_format)
            if target_format is not None and is_supported_image:
                final_ext = target_format
            elif resolved_media_ext is not None:
                final_ext = resolved_media_ext
            elif obfuscate_filenames:
                final_ext = orig_ext_lower
            else:
                final_ext = orig_ext
            if obfuscate_filenames:
                if not save_order:
                    mask = string.digits + string.ascii_uppercase
                    candidate_base = ''.join(random.choice(mask) for i in range(bits))
                else:
                    mask = string.ascii_uppercase
                    prefix_width = len(str(total))
                    candidate_base = f'{index:0{prefix_width}d}' + ''.join(random.choice(mask) for i in range(bits - prefix_width))
                target = candidate_base + final_ext
            else:
                target = base_name + final_ext
            if target.lower() in used_lower or (target.lower() != file.lower() and target.lower() in existing_lower):
                t_base, t_ext = os.path.splitext(target)
                suffix = 1
                while f'{t_base}_{suffix}{t_ext}'.lower() in used_lower or f'{t_base}_{suffix}{t_ext}'.lower() in existing_lower:
                    suffix += 1
                target = f'{t_base}_{suffix}{t_ext}'
            used_lower.add(target.lower())
            targets.append(target)
        src_col = min(max((len(f) for f in files), default=12), 30)
        dst_col = min(max((len(t) for t in targets), default=12), 30)
        for file, target in zip(files, targets):
            src_path = os.path.join(current_path, file)
            dst_path = os.path.join(current_path, target)
            old_size = os.path.getsize(src_path)
            is_img = is_image_file(src_path)
            is_med = is_media_file(src_path)
            needs_image_transform = is_img and (
                compress_quality != 100
                or resize_params is not None
                or color_depth is not None
                or target_format is not None
            )
            needs_media_transform = is_med and media_transform_applies(
                src_path,
                compress_quality=media_quality,
                resize_params=media_resolution,
                bitrate_params=media_bitrate,
                target_media_format=target_media_format,
            )
            if write_changes:
                if needs_image_transform:
                    if src_path.lower() == dst_path.lower():
                        if src_path != dst_path:
                            os.rename(src_path, dst_path)
                        process_image(dst_path, dst_path, compress_quality, resize_params, color_depth, strip_metadata=strip_metadata)
                    else:
                        if process_image(src_path, dst_path, compress_quality, resize_params, color_depth, strip_metadata=strip_metadata):
                            os.remove(src_path)
                elif needs_media_transform:
                    if src_path.lower() == dst_path.lower():
                        if src_path != dst_path:
                            os.rename(src_path, dst_path)
                        process_media(dst_path, dst_path, media_quality, media_resolution, media_bitrate, strip_metadata=strip_metadata)
                    else:
                        if process_media(src_path, dst_path, media_quality, media_resolution, media_bitrate, strip_metadata=strip_metadata):
                            os.remove(src_path)
                else:
                    if src_path != dst_path:
                        os.rename(src_path, dst_path)
                    if strip_metadata and is_metadata_supported(dst_path):
                        if is_img:
                            strip_image_metadata(dst_path)
                        else:
                            strip_metadata_for_file(dst_path)
                if (edit_time is not None or creation_time is not None) and os.path.exists(dst_path):
                    set_file_timestamps(dst_path, edit_time=edit_time, creation_time=creation_time)
                new_size = os.path.getsize(dst_path) if os.path.exists(dst_path) else old_size
            else:
                new_size = old_size
            pct = round((new_size / old_size) * 100) if old_size > 0 else 100
            size_info = f'({format_size(old_size)}/{format_size(new_size)} {pct}%)'
            print(f'{file[:src_col]:<{src_col}} => {target[:dst_col]:<{dst_col}} {size_info}')
    return 0


def check_dublicates(root_path):
    dublicate_counter = 0
    digests = dict()
    for current_path, folders, files in os.walk(root_path):
        files.sort(key=lambda f: int(''.join(filter(str.isdigit, f)) or -1))
        for file in files:
            full_path = os.path.join(current_path, file)
            hasher = hashlib.md5()
            with open(full_path, 'rb') as f:
                for chunk in iter(lambda: f.read(65536), b''):
                    hasher.update(chunk)
            digest = hasher.hexdigest()
            rel_path = os.path.relpath(full_path, root_path)
            if digest in digests:
                print(f'{rel_path} == {digests[digest]}')
                dublicate_counter += 1
            else:
                digests[digest] = rel_path
    return dublicate_counter


def run_interactive_cycle():
    path = input('\nInput Path and press Enter to continue...\n').strip().strip('"').strip("'")
    if not os.path.isdir(path):
        print('Specified path does not exist or is not a directory!')
        return
    while dublicates := check_dublicates(path) != 0:
        if not bool(input('Duplicate files with different names were found in the specified path. Fix it and press Enter (RECOMMENDED) to repeat or type any value to continue anyway?\n')):
            continue
        else:
            break
    resolutions, depths, formats = inspect_images(path)
    media_resolutions, video_bitrates, audio_bitrates, video_formats, audio_formats = inspect_media(path)
    obfuscate_filenames = not bool(input('Enable obfuscation? Press Enter to enable random renaming files (RECOMMENDED) or type any value to disable (save original file names)\n'))
    if obfuscate_filenames:
        save_order = not bool(input('Keep the original alphabetical order? Press Enter to keep (RECOMMENDED) or type any value to not keep (random)\n'))
    else:
        save_order = True
    strip_metadata = not bool(input('Strip metadata from all supported files (images, documents, audio, video, archives)? Press Enter to strip (RECOMMENDED) or type any value to keep\n'))
    edit_time = None
    creation_time = None
    change_timestamps = bool(input('Change file creation and modification timestamps? Press Enter to skip (default) or type any value to configure\n'))
    if change_timestamps:
        edit_time_input = input('New modification time? Press Enter to skip, enter "+" for current time, or use format YYYY.MM.DD HH:MM:SS\n')
        edit_time = parse_datetime_input(edit_time_input)
        creation_time_input = input('New creation time? Press Enter to skip, enter "+" for current time, or use format YYYY.MM.DD HH:MM:SS\n')
        creation_time = parse_datetime_input(creation_time_input)
    target_format = None
    compress_images = False
    compress_quality = 100
    resize_params = None
    color_depth = None
    target_media_format = None
    compress_media = False
    media_quality = 100
    media_resolution = None
    media_bitrate = None
    use_media_tools = bool(input('Use media tools (format, compress, resolution, bitrate, color depth)? Press Enter now to pass (RECOMMENDED) or type any value to configure\n'))
    if use_media_tools:
        if formats:
            print(f'Current image format(s): {format_counter(formats, empty_msg="no supported images found")}')
            target_format_input = input('Convert all images to a single format? Press Enter to keep original (RECOMMENDED) or enter: png, jpg, webp, ico\n')
            target_format = parse_target_format(target_format_input)
            compress_images = bool(input('Compress photos? Press Enter now to pass (RECOMMENDED) or type any value to compress photos\n'))
            if compress_images:
                try:
                    compress_quality = int(input('Setup image compression quality level 1 .. 99 (85 RECOMMENDED) and press Enter\n'))
                    if not (1 <= compress_quality <= 99):
                        print('Compression quality level out of range! Setting default value: 85')
                        compress_quality = 85
                except ValueError:
                    print('Compression quality level out of range! Setting default value: 85')
                    compress_quality = 85
            print(f'Current image resolution(s): {format_counter(resolutions, empty_msg="no supported images found")}')
            resize_input = input('Resize images? Press Enter to skip (RECOMMENDED) or enter WxH (1 - 1024, 2 - 1280, 3 - 1366, 4 - 1600, 5 - 1920, 6 - 2560, 7 - 2880, 8 - 3072, 9 - 3840, 0 - Custom WxH or percent e.g. 50%)\n')
            if resize_input.strip() == '0':
                custom_resize = input('Enter custom width (e.g. 2000), exact WxH (e.g. 1920x1080), or percent (e.g. 50%)\n')
                resize_params = parse_resize(custom_resize, allow_presets=False)
            else:
                resize_params = parse_resize(resize_input, allow_presets=True)
            print(f'Current image color depth(s): {format_counter(depths, empty_msg="no supported images found")}')
            color_depth_input = input('Change color depth? Press Enter to keep current (RECOMMENDED) or enter: 32 (RGBA), 24 (RGB), 8 (256 colors), gray (8-bit grayscale), 1 (1-bit B&W)\n')
            color_depth = parse_color_depth(color_depth_input)
        if video_formats or audio_formats:
            if not is_ffmpeg_available():
                print_ffmpeg_unavailable_notice()
            else:
                all_media_formats = video_formats + audio_formats
                print(f'Current media format(s): {format_counter(all_media_formats, empty_msg="no supported media found")}')
                target_media_input = input('Convert media format? Press Enter to keep original (RECOMMENDED) or enter video (mp4, mkv, webm, mov, avi), audio (mp3, m4a, aac, ogg, opus, flac, wav - also extracts audio from video), or video/audio pair (e.g. mp4/mp3, mp4/-, -/mp3)\n')
                target_media_format = parse_target_media_format(target_media_input)
                compress_media = bool(input('Compress audio/video? Press Enter now to pass (RECOMMENDED) or type any value to compress media\n'))
                if compress_media:
                    try:
                        media_quality = int(input('Setup media compression quality level 1 .. 99 (75 RECOMMENDED) and press Enter\n'))
                        if not (1 <= media_quality <= 99):
                            print('Compression quality level out of range! Setting default value: 75')
                            media_quality = 75
                    except ValueError:
                        print('Compression quality level out of range! Setting default value: 75')
                        media_quality = 75
                video_target_ext = target_media_format.get('video') if isinstance(target_media_format, dict) else target_media_format
                if video_formats and video_target_ext not in TARGET_AUDIO_FORMATS:
                    print(f'Current video resolution(s): {format_counter(media_resolutions, empty_msg="unavailable (install ffprobe)")}')
                    media_res_input = input('Change video resolution? Press Enter to skip (RECOMMENDED) or enter preset (1 - 360p, 2 - 480p, 3 - 720p, 4 - 1080p, 5 - 1440p, 6 - 4K, 0 - Custom WxH, width, height e.g. 720p, or percent e.g. 50%)\n')
                    if media_res_input.strip() == '0':
                        custom_media_res = input('Enter custom width (e.g. 1280), height (e.g. 720p), exact WxH (e.g. 1280x720), or percent (e.g. 50%)\n')
                        media_resolution = parse_media_resolution(custom_media_res, allow_presets=False)
                    else:
                        media_resolution = parse_media_resolution(media_res_input, allow_presets=True)
                if video_formats:
                    print(f'Current video bitrate(s): {format_counter(video_bitrates, empty_msg="unavailable (install ffprobe)")}')
                if audio_formats:
                    print(f'Current audio bitrate(s): {format_counter(audio_bitrates, empty_msg="unavailable")}')
                media_bitrate_input = input('Change media bitrate? Press Enter to keep current (RECOMMENDED) or enter value (e.g. 2M, 2500k, 192k, or video/audio like 2M/128k)\n')
                media_bitrate = parse_media_bitrate(media_bitrate_input)
        if not formats and not video_formats and not audio_formats:
            print('No supported image or media files found in the specified path.')
    run_preview = bool(input('PREVIEW? Press Enter to skip preview (NO by default) or type any value to preview\n'))
    if run_preview:
        obfuscate(
            path,
            obfuscate_filenames,
            save_order,
            compress_quality,
            resize_params,
            color_depth,
            target_format,
            strip_metadata,
            False,
            media_quality,
            media_resolution,
            media_bitrate,
            target_media_format,
            edit_time,
            creation_time,
        )
    create_backup = not bool(input('Create ZIP backup before writing changes? Press Enter to create backup (RECOMMENDED) or type any value to skip\n'))
    edit_time_str = format_timestamp_value(edit_time)
    creation_time_str = format_timestamp_value(creation_time)
    print(
        f'{path=}, {obfuscate_filenames=}, {save_order=}, {strip_metadata=}, '
        f'edit_time={edit_time_str}, creation_time={creation_time_str}, {use_media_tools=}, '
        f'{target_format=}, {compress_quality=}, {resize_params=}, {color_depth=}, '
        f'{target_media_format=}, {media_quality=}, {media_resolution=}, {media_bitrate=}, {create_backup=}'
    )
    write_changes = bool(input('Confirm and start writing changes with these parameters? Press Enter to cancel (SAFE) or type any value to start immediately\n'))
    if write_changes:
        if create_backup:
            create_zip_backup(path)
        obfuscate(
            path,
            obfuscate_filenames,
            save_order,
            compress_quality,
            resize_params,
            color_depth,
            target_format,
            strip_metadata,
            True,
            media_quality,
            media_resolution,
            media_bitrate,
            target_media_format,
            edit_time,
            creation_time,
        )
    else:
        print('Operation cancelled. No changes were written.')


def main():
    if not is_ffmpeg_available():
        print_ffmpeg_unavailable_notice()
    while (True):
        run_interactive_cycle()


if __name__ == "__main__":
    main()
