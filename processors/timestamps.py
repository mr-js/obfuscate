import os
import sys
import time
import ctypes
import shutil
import tempfile
import subprocess
from datetime import datetime


WINDOWS_EPOCH_OFFSET = 11644473600
_LINUX_CRTIME_WARNED = False


def parse_datetime_input(raw_value):
    value = raw_value.strip()
    if not value:
        return None
    if value == '+':
        return datetime.now().replace(microsecond=0)
    for fmt in ('%Y.%m.%d %H:%M:%S', '%Y.%m.%d %H:%M', '%Y.%m.%d'):
        try:
            return datetime.strptime(value, fmt)
        except ValueError:
            continue
    print('Invalid datetime format! Expected YYYY.MM.DD HH:MM:SS or "+". Skipping.')
    return None


def format_timestamp_value(value):
    if value is None:
        return 'None'
    if isinstance(value, datetime):
        return value.strftime('%Y.%m.%d %H:%M:%S')
    if isinstance(value, (int, float)):
        return datetime.fromtimestamp(value).strftime('%Y.%m.%d %H:%M:%S')
    return str(value)


def _to_unix_timestamp(value):
    if value is None:
        return None
    if value in ('+', 'now'):
        return datetime.now().timestamp()
    if isinstance(value, datetime):
        return value.timestamp()
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        parsed = parse_datetime_input(value)
        return parsed.timestamp() if parsed is not None else None
    return None


def _set_windows_timestamps(path, edit_ts, creation_ts):
    from ctypes import wintypes

    FILE_WRITE_ATTRIBUTES = 0x0100
    FILE_SHARE_READ = 0x00000001
    FILE_SHARE_WRITE = 0x00000002
    FILE_SHARE_DELETE = 0x00000004
    OPEN_EXISTING = 3
    FILE_ATTRIBUTE_NORMAL = 0x00000080
    FILE_FLAG_BACKUP_SEMANTICS = 0x02000000
    INVALID_HANDLE_VALUE = wintypes.HANDLE(-1).value

    kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel32.CreateFileW.argtypes = [
        wintypes.LPCWSTR,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.LPVOID,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.HANDLE,
    ]
    kernel32.CreateFileW.restype = wintypes.HANDLE
    kernel32.SetFileTime.argtypes = [
        wintypes.HANDLE,
        ctypes.POINTER(wintypes.FILETIME),
        ctypes.POINTER(wintypes.FILETIME),
        ctypes.POINTER(wintypes.FILETIME),
    ]
    kernel32.SetFileTime.restype = wintypes.BOOL
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.CloseHandle.restype = wintypes.BOOL

    def to_filetime(unix_ts):
        ticks = int(round((unix_ts + WINDOWS_EPOCH_OFFSET) * 10_000_000))
        if ticks < 0:
            ticks = 0
        return wintypes.FILETIME(ticks & 0xFFFFFFFF, (ticks >> 32) & 0xFFFFFFFF)

    handle = kernel32.CreateFileW(
        path,
        FILE_WRITE_ATTRIBUTES,
        FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE,
        None,
        OPEN_EXISTING,
        FILE_ATTRIBUTE_NORMAL | FILE_FLAG_BACKUP_SEMANTICS,
        None,
    )
    if handle == INVALID_HANDLE_VALUE:
        raise OSError(ctypes.get_last_error(), f'CreateFileW failed for {path}')
    try:
        ct_ft = to_filetime(creation_ts) if creation_ts is not None else None
        at_ft = to_filetime(edit_ts) if edit_ts is not None else None
        mt_ft = to_filetime(edit_ts) if edit_ts is not None else None
        ok = kernel32.SetFileTime(
            handle,
            ctypes.byref(ct_ft) if ct_ft is not None else None,
            ctypes.byref(at_ft) if at_ft is not None else None,
            ctypes.byref(mt_ft) if mt_ft is not None else None,
        )
        if not ok:
            raise OSError(ctypes.get_last_error(), f'SetFileTime failed for {path}')
    finally:
        kernel32.CloseHandle(handle)
    return True


def _set_macos_creation_time(path, creation_ts):
    class AttrList(ctypes.Structure):
        _fields_ = [
            ('bitmapcount', ctypes.c_uint16),
            ('reserved', ctypes.c_uint16),
            ('commonattr', ctypes.c_uint32),
            ('volattr', ctypes.c_uint32),
            ('dirattr', ctypes.c_uint32),
            ('fileattr', ctypes.c_uint32),
            ('forkattr', ctypes.c_uint32),
        ]

    class TimeSpec(ctypes.Structure):
        _fields_ = [
            ('tv_sec', ctypes.c_long),
            ('tv_nsec', ctypes.c_long),
        ]

    ATTR_BIT_MAP_COUNT = 5
    ATTR_CMN_CRTIME = 0x00000200

    sec = int(creation_ts)
    nsec = int(round((creation_ts - sec) * 1_000_000_000))
    if nsec >= 1_000_000_000:
        sec += 1
        nsec -= 1_000_000_000
    elif nsec < 0:
        sec -= 1
        nsec += 1_000_000_000

    libc = ctypes.CDLL('/usr/lib/libSystem.B.dylib', use_errno=True)
    libc.setattrlist.argtypes = [
        ctypes.c_char_p,
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.c_size_t,
        ctypes.c_uint32,
    ]
    libc.setattrlist.restype = ctypes.c_int

    attrlist = AttrList(ATTR_BIT_MAP_COUNT, 0, ATTR_CMN_CRTIME, 0, 0, 0, 0)
    ts = TimeSpec(sec, nsec)
    res = libc.setattrlist(
        os.fsencode(path),
        ctypes.byref(attrlist),
        ctypes.byref(ts),
        ctypes.sizeof(ts),
        0,
    )
    if res == 0:
        return True

    setfile_bin = shutil.which('SetFile')
    if setfile_bin:
        dt_str = datetime.fromtimestamp(creation_ts).strftime('%m/%d/%Y %H:%M:%S')
        proc = subprocess.run([setfile_bin, '-d', dt_str, path], capture_output=True, text=True)
        return proc.returncode == 0
    return False


def _reset_posix_birthtime_to_now(path):
    directory = os.path.dirname(os.path.abspath(path))
    ext = os.path.splitext(path)[1]
    fd, tmp_path = tempfile.mkstemp(dir=directory, suffix=ext)
    os.close(fd)
    try:
        shutil.copyfile(path, tmp_path)
        shutil.copymode(path, tmp_path)
        os.replace(tmp_path, path)
        return True
    except Exception:
        if os.path.exists(tmp_path):
            os.remove(tmp_path)
        raise


def set_file_timestamps(path, edit_time = None, creation_time = None):
    global _LINUX_CRTIME_WARNED
    edit_ts = _to_unix_timestamp(edit_time)
    creation_ts = _to_unix_timestamp(creation_time)
    if edit_ts is None and creation_ts is None:
        return False
    try:
        if sys.platform == 'win32':
            return _set_windows_timestamps(path, edit_ts, creation_ts)
        if sys.platform == 'darwin':
            if creation_ts is not None:
                _set_macos_creation_time(path, creation_ts)
            if edit_ts is not None:
                os.utime(path, (edit_ts, edit_ts))
            return True
        st = os.stat(path)
        target_atime = edit_ts if edit_ts is not None else st.st_atime
        target_mtime = edit_ts if edit_ts is not None else st.st_mtime
        if creation_ts is not None:
            if abs(creation_ts - time.time()) <= 60:
                _reset_posix_birthtime_to_now(path)
            elif not _LINUX_CRTIME_WARNED:
                print('Note: Linux does not allow setting arbitrary file creation times (btime) from userspace; modification time is applied.')
                _LINUX_CRTIME_WARNED = True
        os.utime(path, (target_atime, target_mtime))
        return True
    except Exception as e:
        print(f'Set file timestamps error {path}: {e}')
        return False
