import os
import struct
import tarfile
import zipfile
import tempfile


SUPPORTED_ARCHIVE_EXTENSIONS = (
    '.zip',
    '.gz',
    '.tar',
    '.tgz',
    '.tbz2',
    '.txz',
)
TAR_DOUBLE_EXTENSIONS = ('.tar.gz', '.tar.bz2', '.tar.xz')
EPOCH_ZIP_DATE = (1980, 1, 1, 0, 0, 0)


def is_supported_archive(path):
    lower = path.lower()
    if lower.endswith(TAR_DOUBLE_EXTENSIONS):
        return True
    return os.path.splitext(lower)[1] in SUPPORTED_ARCHIVE_EXTENSIONS


def _strip_zip_metadata(path):
    directory = os.path.dirname(os.path.abspath(path))
    fd, tmp_path = tempfile.mkstemp(dir=directory, suffix='.zip')
    os.close(fd)
    try:
        with zipfile.ZipFile(path, 'r') as zin, zipfile.ZipFile(tmp_path, 'w') as zout:
            zout.comment = b''
            for item in zin.infolist():
                data = zin.read(item.filename)
                info = zipfile.ZipInfo(item.filename, date_time=EPOCH_ZIP_DATE)
                info.compress_type = item.compress_type
                info.comment = b''
                info.extra = b''
                info.create_system = 0
                info.external_attr = 0
                zout.writestr(info, data)
        os.replace(tmp_path, path)
        return True
    except Exception:
        if os.path.exists(tmp_path):
            os.remove(tmp_path)
        raise


def _strip_gzip_metadata(path):
    with open(path, 'rb') as f:
        data = f.read()
    if len(data) < 18 or data[:2] != b'\x1f\x8b':
        return False
    cm = data[2]
    flg = data[3]
    xfl = data[8]
    pos = 10
    n = len(data)
    if flg & 0x04:
        if pos + 2 > n:
            return False
        xlen = struct.unpack('<H', data[pos:pos + 2])[0]
        pos += 2 + xlen
    if flg & 0x08:
        end = data.find(b'\x00', pos)
        if end == -1:
            return False
        pos = end + 1
    if flg & 0x10:
        end = data.find(b'\x00', pos)
        if end == -1:
            return False
        pos = end + 1
    if flg & 0x02:
        pos += 2
    if pos >= n:
        return False
    clean_header = bytes([0x1F, 0x8B, cm, flg & 0x01, 0, 0, 0, 0, xfl, 255])
    directory = os.path.dirname(os.path.abspath(path))
    fd, tmp_path = tempfile.mkstemp(dir=directory, suffix='.gz')
    try:
        with os.fdopen(fd, 'wb') as f:
            f.write(clean_header)
            f.write(data[pos:])
        os.replace(tmp_path, path)
        return True
    except Exception:
        if os.path.exists(tmp_path):
            os.remove(tmp_path)
        raise


def _strip_tar_metadata(path):
    lower = path.lower()
    if lower.endswith(('.tar.gz', '.tgz')):
        write_mode = 'w:gz'
    elif lower.endswith(('.tar.bz2', '.tbz2')):
        write_mode = 'w:bz2'
    elif lower.endswith(('.tar.xz', '.txz')):
        write_mode = 'w:xz'
    else:
        write_mode = 'w'
    directory = os.path.dirname(os.path.abspath(path))
    fd, tmp_path = tempfile.mkstemp(dir=directory, suffix='.tar')
    os.close(fd)
    try:
        with tarfile.open(path, 'r:*') as tin, tarfile.open(tmp_path, write_mode) as tout:
            for member in tin.getmembers():
                fileobj = tin.extractfile(member) if member.isfile() else None
                clean_info = tarfile.TarInfo(name=member.name)
                clean_info.type = member.type
                clean_info.size = member.size if member.isfile() else 0
                clean_info.mode = member.mode
                clean_info.linkname = member.linkname
                clean_info.uid = 0
                clean_info.gid = 0
                clean_info.uname = ''
                clean_info.gname = ''
                clean_info.mtime = 0
                clean_info.pax_headers = {}
                tout.addfile(clean_info, fileobj)
        os.replace(tmp_path, path)
        if write_mode == 'w:gz':
            _strip_gzip_metadata(path)
        return True
    except Exception:
        if os.path.exists(tmp_path):
            os.remove(tmp_path)
        raise


def strip_archive_metadata(path):
    try:
        lower = path.lower()
        if lower.endswith('.zip'):
            return _strip_zip_metadata(path)
        if lower.endswith(TAR_DOUBLE_EXTENSIONS) or lower.endswith(('.tar', '.tgz', '.tbz2', '.txz')):
            return _strip_tar_metadata(path)
        if lower.endswith('.gz'):
            return _strip_gzip_metadata(path)
        return False
    except Exception as e:
        print(f'Strip archive metadata error {path}: {e}')
        return False
