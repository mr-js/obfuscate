import os
from processors.images import (
    SUPPORTED_IMAGE_EXTENSIONS,
    RESIZE_PRESETS,
    ICO_SIZES,
    get_color_depth_label,
    inspect_images,
    parse_target_format,
    parse_resize,
    parse_color_depth,
    save_ico,
    process_image,
    strip_image_metadata,
)
from processors.documents import (
    SUPPORTED_DOCUMENT_EXTENSIONS,
    strip_document_metadata,
)
from processors.media import (
    SUPPORTED_AUDIO_EXTENSIONS,
    SUPPORTED_VIDEO_EXTENSIONS,
    SUPPORTED_MEDIA_EXTENSIONS,
    TARGET_VIDEO_FORMATS,
    TARGET_AUDIO_FORMATS,
    MEDIA_RESOLUTION_PRESETS,
    is_ffmpeg_available,
    print_ffmpeg_unavailable_notice,
    format_bitrate,
    is_video_file,
    is_audio_file,
    is_media_file,
    inspect_media,
    parse_target_media_format,
    resolve_target_media_ext,
    parse_media_resolution,
    parse_media_bitrate,
    media_transform_applies,
    build_ffmpeg_command,
    process_media,
    strip_media_metadata,
)
from processors.archives import (
    SUPPORTED_ARCHIVE_EXTENSIONS,
    is_supported_archive,
    strip_archive_metadata,
)
from processors.timestamps import (
    parse_datetime_input,
    format_timestamp_value,
    set_file_timestamps,
)


def is_image_file(path):
    return os.path.splitext(path)[1].lower() in SUPPORTED_IMAGE_EXTENSIONS


def is_metadata_supported(path):
    ext = os.path.splitext(path)[1].lower()
    return (
        ext in SUPPORTED_IMAGE_EXTENSIONS
        or ext in SUPPORTED_DOCUMENT_EXTENSIONS
        or ext in SUPPORTED_MEDIA_EXTENSIONS
        or is_supported_archive(path)
    )


def strip_metadata_for_file(path):
    ext = os.path.splitext(path)[1].lower()
    if ext in SUPPORTED_IMAGE_EXTENSIONS:
        return strip_image_metadata(path)
    if ext in SUPPORTED_DOCUMENT_EXTENSIONS:
        return strip_document_metadata(path)
    if ext in SUPPORTED_MEDIA_EXTENSIONS:
        return strip_media_metadata(path)
    if is_supported_archive(path):
        return strip_archive_metadata(path)
    return False
