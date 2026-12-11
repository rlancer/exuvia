"""Whether a file has changed since it was last read, without reading it.

A modification time and a size are not enough: ``cp -p``, ``rsync -t``, an
unpacked archive and a restored backup all set the time to what it was, and
an edit can keep the size. The time of the last change cannot be set that
way: ``st_ctime`` on POSIX, and NTFS's ChangeTime on Windows, where Python's
``st_ctime`` is when the file was created. A filesystem that keeps no such
time (FAT) leaves the modification time, size and inode.
"""

from __future__ import annotations

import os
import sys
from typing import Iterable

# (path, modified, changed, size, inode), times in ns since the epoch.
Stamp = tuple[str, int, int, int, int]

# How long a file has to have been left alone before its stamp says that it
# has not changed since: one written in the clock tick its stamp was taken in
# could change again without its stamp changing.
SETTLE_NS = 2_000_000_000

if sys.platform == "win32":
    import ctypes
    import struct
    from ctypes import wintypes

    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _open = _kernel32.CreateFileW
    _open.argtypes = [
        wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE,
    ]
    _open.restype = wintypes.HANDLE
    _close = _kernel32.CloseHandle
    _close.argtypes = [wintypes.HANDLE]
    _by_handle = _kernel32.GetFileInformationByHandleEx
    _by_handle.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    # Windows 11 24H2 and later: all of a stamp in one call, without opening
    # the file. Without it a stamp takes about three times as long.
    _by_name = getattr(_kernel32, "GetFileInformationByName", None)
    if _by_name is not None:
        _by_name.argtypes = [wintypes.LPCWSTR, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    # FILE_STAT_BASIC_INFORMATION: id, created, accessed, modified, changed, allocated, size, attributes
    _STAT = struct.Struct("<7qI44x")
    _REPARSE_POINT = 0x400

    def _ns(ticks: int) -> int:
        """A Windows time (100 ns since 1601, 0 for none) as ns since the epoch."""
        return (ticks - 116_444_736_000_000_000) * 100 if ticks else 0

    def _change_time(path: str) -> int:
        """The file's ChangeTime in ns, 0 when it cannot be read."""
        # FILE_READ_ATTRIBUTES, shared with everyone, OPEN_EXISTING, FILE_FLAG_BACKUP_SEMANTICS (folders too)
        handle = _open(path, 0x80, 7, None, 3, 0x02000000, None)
        if handle == wintypes.HANDLE(-1).value:
            return 0
        try:
            buf = ctypes.create_string_buffer(40)  # FILE_BASIC_INFO
            return _ns(struct.unpack_from("<q", buf, 24)[0]) if _by_handle(handle, 0, buf, len(buf)) else 0
        finally:
            _close(handle)

    def stamp(path: str) -> Stamp:
        """``path``'s stamp, which any later change to the file changes. Raises OSError."""
        if _by_name is not None:
            buf = ctypes.create_string_buffer(_STAT.size)
            if _by_name(path, 3, buf, _STAT.size):  # FileStatBasicByNameInfo
                ino, _, _, modified, changed, _, size, attributes = _STAT.unpack(buf)
                if not attributes & _REPARSE_POINT:  # a link: what it points to is stamped, below
                    return path, _ns(modified), _ns(changed), size, ino
        st = os.stat(path)
        return path, st.st_mtime_ns, _change_time(path), st.st_size, st.st_ino

else:

    def stamp(path: str) -> Stamp:
        """``path``'s stamp, which any later change to the file changes. Raises OSError."""
        st = os.stat(path)
        return path, st.st_mtime_ns, st.st_ctime_ns, st.st_size, st.st_ino


def settled(stamps: Iterable[Stamp], now: int) -> bool:
    """Whether none of the files had changed for a while at ``now``
    (``time.time_ns()`` from before their stamps were taken), so what is
    read from them now may be kept for as long as their stamps are the same."""
    return all(now - max(modified, changed) > SETTLE_NS for _, modified, changed, _, _ in stamps)
