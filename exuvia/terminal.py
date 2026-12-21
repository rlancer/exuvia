"""Whether a person is at the other end of a standard stream."""

from __future__ import annotations

import io
import os
from typing import Any


def is_terminal(stream: Any) -> bool:
    """True when ``stream`` is a terminal a person can type into or read.

    ``stream.isatty()`` alone does not say that on Windows: ``NUL`` (``< NUL``,
    ``subprocess.DEVNULL``) is a character device, so ``isatty()`` is True for
    it, and ``getpass``, which reads the console rather than stdin, then waits
    for a key that never comes (#541). There the stream must also be a console.
    """
    try:
        if not stream.isatty():
            return False
    except (AttributeError, ValueError, OSError):
        return False
    if os.name != "nt":
        return True
    try:
        fd = stream.fileno()
    except (AttributeError, ValueError, OSError, io.UnsupportedOperation):
        return True  # no file behind it: a stand-in that says it is a terminal
    try:
        import ctypes
        import msvcrt

        mode = ctypes.c_ulong()
        handle = ctypes.c_void_p(msvcrt.get_osfhandle(fd))
        return bool(ctypes.windll.kernel32.GetConsoleMode(handle, ctypes.byref(mode)))  # type: ignore[attr-defined]
    except (AttributeError, ValueError, OSError):
        return False
