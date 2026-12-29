"""One encoder on the large answer in a process of its own: how far the
process's peak memory rises while it writes. ``python memory.py ENCODER ROWS``."""

from __future__ import annotations

import ctypes
import json
import sys
from pathlib import Path


def peak_and_now() -> tuple[int, int]:
    """The process's peak and current resident memory, in bytes."""
    if sys.platform == "win32":
        from ctypes import wintypes

        class Counters(ctypes.Structure):
            _fields_ = [("cb", wintypes.DWORD), ("faults", wintypes.DWORD)] + [
                (n, ctypes.c_size_t) for n in ("peak", "now", "a", "b", "c", "d", "e", "f")
            ]

        c = Counters(cb=ctypes.sizeof(Counters))
        kernel = ctypes.WinDLL("kernel32")
        kernel.GetCurrentProcess.restype = wintypes.HANDLE
        info = kernel.K32GetProcessMemoryInfo
        info.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD]
        if not info(kernel.GetCurrentProcess(), ctypes.byref(c), c.cb):
            raise OSError("GetProcessMemoryInfo failed")
        return c.peak, c.now
    import resource

    unit = 1 if sys.platform == "darwin" else 1024
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * unit
    return peak, peak


def main(name: str, rows: int) -> None:
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    from lib.encoders import EXACT, encode_written, json_table_duckdb
    from lib.payloads import MIXED, big, connect

    con = connect()
    if name == "duckdb_sql":
        encode_written(json_table_duckdb(con.sql(MIXED.format(n=10)), True, 10))
        start = peak_and_now()[1]
        body = encode_written(json_table_duckdb(con.sql(MIXED.format(n=rows)), True, rows))
        encode = 0
    else:
        start = peak_and_now()[1]
        content = big(con, rows)
        held, now = peak_and_now()
        body = EXACT[name](content)
        encode = peak_and_now()[0] - max(held, now)
    print(json.dumps({"encode_mb": encode / 2**20, "total_mb": (peak_and_now()[0] - start) / 2**20, "answer_mb": len(body) / 2**20}))


if __name__ == "__main__":
    main(sys.argv[1], int(sys.argv[2]))
