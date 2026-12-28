# obfuscate
Obfuscate your file names for privacy, strip metadata across images, documents, audio, video, and archives, reset file creation and modification timestamps, convert formats, resize, adjust color depth or bitrate, and compress media for speed and space.

![obfuscate](/images/obfuscate_0.png)

## Requirements
```bash
pip install -r requirements.txt
```

Optional system dependency for audio/video media tools (conversion, compression, resolution, bitrate) and full video metadata stripping:
- **Windows:** `winget install Gyan.FFmpeg` (or `choco install ffmpeg`)
- **macOS:** `brew install ffmpeg`
- **Linux:** `sudo apt install ffmpeg`

Make sure `ffmpeg` (and `ffprobe`) are available in your system `PATH`. If `ffmpeg` is not found at startup, the program notifies you with installation steps; filename obfuscation, image tools, timestamp updates, document/archive/audio metadata stripping, and ZIP backups continue to work normally.

## Project Structure
```text
obfuscate/
├── obfuscate.py
├── processors/
│   ├── __init__.py
│   ├── images.py
│   ├── documents.py
│   ├── media.py
│   ├── archives.py
│   └── timestamps.py
├── tests/
│   └── test_obfuscate.py
├── pytest.ini
├── obfuscate.spec
└── requirements.txt
```

## Usage
Just run the program and follow the interactive prompts:

![obfuscate](/images/obfuscate_1.png)
![obfuscate](/images/obfuscate_2.png)

1. **Startup check** — checks if `ffmpeg` is available in `PATH` and prints install instructions if missing.
2. **Path** — target folder (processed recursively across all nested subfolders).
3. **Duplicate check** — scans all files recursively by MD5 hash before any changes.
4. **Obfuscation** — random 8-character filenames with optional original order preservation.
5. **Metadata stripping** — enabled by default; removes metadata from all supported images, documents, audio, video, and archives even when compression/resize/conversion are off.
6. **File timestamps** — skipped by default (`Enter`); enable to set a custom **modification time** and/or **creation time** for all processed files using `YYYY.MM.DD HH:MM:SS` (also accepts `YYYY.MM.DD HH:MM` or `YYYY.MM.DD`) or `+` for the current time. Timestamps are applied after all renames and file transformations finish.
7. **Media tools** — skipped by default (`Enter`); enable to configure:
   - **Images** (shown when supported images are present): unified format conversion (`png`, `jpg`, `webp`, `ico`), compression (`1..99`), width-based resize presets or custom dimensions, and color depth (`32`, `24`, `8`, `gray`, `1`).
   - **Audio / Video** (shown when supported media are present and `ffmpeg` is installed): single or paired `video/audio` format conversion (`mp4/mp3`, `mp4/-`, `-/mp3`, or a single format), compression (`1..99`), video resolution presets or custom dimensions, and video/audio bitrate.
8. **Preview** — skipped by default (`Enter`); type any value to preview all target filenames before writing.
9. **ZIP backup** — enabled by default (`Enter`); archives the entire target folder (including all nested and empty subfolders) into the parent directory as `<folder_name>_Backup_YYMMDD_HHMMSS.zip` with a `tqdm` progress bar.
10. **Confirm & start** — prints all selected parameters; press `Enter` to cancel safely or type any value to write changes immediately.

> [!WARNING]
> Be careful! If you confirm writing changes and skip the ZIP backup, the obfuscation and processing of all files in the specified directory will be performed immediately, and it will be impossible to restore the previous file names (since the purpose of the program is obfuscation without the possibility of recovery).
> During metadata stripping or media/image processing, even with filename obfuscation turned off, processed files are recreated based on their contents, which resets basic file attributes unless custom creation/modification timestamps are specified.

## Supported Formats & Metadata Stripping

| Category | Supported Extensions | Metadata Stripping Method |
|---|---|---|
| **Images** | `.jpg`, `.jpeg`, `.png`, `.webp`, `.bmp`, `.ico`, `.tif`, `.tiff`, `.gif` | Lossless header/chunk removal for JPEG (EXIF orientation auto-applied), PNG (`tEXt`/`zTXt`/`iTXt`/`eXIf`/`tIME`), and WebP (`EXIF`/`XMP `); clean re-save for other formats and active transforms |
| **Documents** | `.pdf`, `.docx`, `.xlsx`, `.pptx`, `.docm`, `.xlsm`, `.pptm`, `.dotx`, `.xltx`, `.potx`, `.vsdx`, `.odt`, `.ods`, `.odp`, `.odg`, `.odf`, `.ott`, `.ots`, `.otp`, `.doc`, `.xls`, `.ppt`, `.vsd`, `.msg`, `.rtf`, `.svg`, `.html`, `.htm`, `.epub` | `pypdf` for PDF; `docProps/*` & ZIP timestamps for OOXML; `meta.xml` for ODF; `\x05SummaryInformation` / `\x05DocumentSummaryInformation` via `olefile` for legacy OLE2; XML/group cleanup for RTF, SVG, HTML, EPUB |
| **Audio** | `.mp3`, `.flac`, `.ogg`, `.opus`, `.m4a`, `.aac`, `.wma`, `.wav`, `.aiff`, `.aif`, `.wv`, `.ape`, `.asf` | `mutagen` tag/cover removal (ID3, Vorbis, FLAC, MP4) and binary RIFF `LIST`/`INFO`/`bext` stripping for WAV |
| **Video** | `.mp4`, `.m4v`, `.mov`, `.mkv`, `.webm`, `.avi`, `.flv`, `.wmv`, `.ts`, `.mts`, `.m2ts`, `.3gp`, `.ogv`, `.mpg`, `.mpeg` | Stream-copy remux via `ffmpeg` (`-c copy -map_metadata -1 -map_chapters -1`); fallback atom removal via `mutagen` for `.mp4`/`.m4v`/`.mov` |
| **Archives** | `.zip`, `.gz`, `.tar`, `.tar.gz`, `.tgz`, `.tar.bz2`, `.tbz2`, `.tar.xz`, `.txz` | Strips comments, extra fields, original filenames (`FNAME`), `uid`/`gid`/`uname`/`gname`, PAX headers, and timestamps |

## Cross-Platform File Timestamps

| OS | Modification Time (`mtime` / `atime`) | Creation Time (`birthtime` / `ctime`) |
|---|---|---|
| **Windows** | WinAPI `SetFileTime` | WinAPI `SetFileTime` (`lpCreationTime`) |
| **macOS** | `os.utime` | `libc.setattrlist` (`ATTR_CMN_CRTIME`) with `SetFile` fallback |
| **Linux** | `os.utime` | Atomic file recreation resets `btime` to current time (`+`); arbitrary past/future `btime` is restricted by the Linux kernel from userspace |

## Examples

### Obfuscation & Console Output

**Sample files (with before/after size and ratio)**
```text
IMG_64790832_02.JPG => GPFA5JYM.jpg (2MB/1MB 50%)
MyBirthday_2008.mp4 => CT6LQSFG.mp4 (45MB/18MB 40%)
AllPasswords_01.doc => S6P45UHJ.doc (120KB/118KB 98%)
```

### Image Format Conversion & Universal ICO

- Supported target formats: `png`, `jpg`, `webp`, `ico`.
- Converting to `ico` automatically centers non-square images on a transparent square canvas and packs a multi-resolution 32-bit RGBA icon (`256, 128, 64, 48, 32, 24, 16` px, ordered largest-first up to the source size) into a single `.ico` file.

### Image Resize Presets

Width-based presets keep the original aspect ratio and never upscale smaller images:

| Option | Target Width |
|---|---|
| `1` | `1024` px |
| `2` | `1280` px |
| `3` | `1366` px |
| `4` | `1600` px |
| `5` | `1920` px |
| `6` | `2560` px |
| `7` | `2880` px |
| `8` | `3072` px |
| `9` | `3840` px |
| `0` | Custom width (e.g. `2000`), exact `WxH` (e.g. `1920x1080`), or percent (e.g. `50%`) |

### Audio & Video Media Tools

- **Target formats:**
  - Single video format (`mp4`, `mkv`, `webm`, `mov`, `avi`) — converts video files only; audio files keep their original format.
  - Single audio format (`mp3`, `m4a`, `aac`, `ogg`, `opus`, `flac`, `wav`) — converts audio files and extracts audio tracks from video files into that format.
  - Paired `video/audio` format (supports `/` or `|`):
    - `mp4/mp3` — converts all video files to `mp4` and all audio files to `mp3`.
    - `mp4/-` — converts video files to `mp4` and leaves audio files unchanged.
    - `-/mp3` — converts audio files to `mp3` and leaves video files unchanged.
  - Files already in the target format skip re-encoding when compression, resolution, and bitrate are left unchanged (metadata stripping still applies).
- **Compression (`1..99`, `75` recommended):** maps automatically to CRF/quality settings (`libx264`, `libvpx-vp9`, `mpeg4`, `libmp3lame`, `libvorbis`, `libopus`, `aac`, `flac`).
- **Video resolution presets** (aspect ratio preserved, even dimensions enforced, no upscaling):

| Option | Preset / Target Width |
|---|---|
| `1` | `360p` (`640` px) |
| `2` | `480p` (`854` px) |
| `3` | `720p` (`1280` px) |
| `4` | `1080p` (`1920` px) |
| `5` | `1440p` (`2560` px) |
| `6` | `4K` (`3840` px) |
| `0` | Custom width (`1280`), height (`720p`), exact `WxH` (`1280x720`), or percent (`50%`) |

- **Bitrate:** single value (`2M`, `2500k`, `192k`) or separate `video/audio` pair (`2M/128k`, `2M/-`, `-/128k` to re-encode audio only while stream-copying video).

### Compression

**Sample photo #1 ORIGINAL (11.1MB)**
![original](/images/original.jpg)

**Sample photo #1 COMPRESSED L85 (4.8MB)**
![compressed](/images/compressed_85.jpg)

**Sample photo #1 COMPRESSED L50 (2.5MB)**
![compressed](/images/compressed_50.jpg)

> [!NOTE]
> "Compress photos" significantly reduces image file sizes (2–5x) with minimal visual loss across JPEG, PNG (adaptive palette quantization + max zlib compression), and WebP. The example above uses a compression value of 50 (range 1 to 99) and reduces the file size by a factor of 4.5 while keeping the resolution of the photo the same!

## Testing
```bash
pytest -v
```

## Building Single EXE (Windows)
```bash
pip install pyinstaller
pyinstaller --clean obfuscate.spec
```
The compiled executable will be placed in `dist/obfuscate.exe`.

## Remarks
- All file names in folders and nested subfolders are obfuscated, while folder names remain unchanged.
- All obfuscated file extensions are converted to lower case.
- Optional numeric prefixing preserves the original alphabetical/numeric sort order.
- Metadata stripping is enabled by default for all supported file categories, including lossless stripping for JPEG, PNG, and WebP when no resize/compression/conversion is requested.
- Custom creation and modification timestamps are applied as the final step after renaming, metadata stripping, and image/media processing so file dates remain exact.
- Duplicate files (different names with identical MD5 content) are detected recursively across all subfolders before processing begins.
- Filename collisions during format conversion without obfuscation are automatically resolved with numeric suffixes (`_1`, `_2`, ...).
- Automatic ZIP backup saves a full copy of the target directory in its parent folder as `<folder_name>_Backup_YYMMDD_HHMMSS.zip` before any changes are written.
