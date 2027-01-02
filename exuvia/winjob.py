"""A Windows job object around a process, so that ending the process ends
everything it started: what a process group does for a runner on POSIX
(pool.kill). Killing a process on Windows leaves its children running, and
once it has gone nothing leads to them any more; a job keeps them all.

The job never ends anything by itself: closing its handle (the hub stopping)
leaves the processes in it as they are, as on POSIX."""

from __future__ import annotations

import subprocess
import sys
from typing import Any

if sys.platform == "win32":
    import ctypes
    from ctypes import wintypes

    CREATE_SUSPENDED = 0x00000004
    EXTENDED_LIMITS = 9  # JobObjectExtendedLimitInformation
    # A program that asks to leave its job (CREATE_BREAKAWAY_FROM_JOB) is
    # refused to start in one that does not allow it.
    LIMIT_BREAKAWAY_OK = 0x00000800
    # Windows only counts a job's memory when the job has a limit on it: this
    # one is out of reach. What a run may use is limits.Watch's to enforce.
    LIMIT_JOB_MEMORY = 0x00000200
    NO_MEMORY_LIMIT = ctypes.c_size_t(-1).value // 4
    ACCOUNTING = 1  # JobObjectBasicAccountingInformation

    class _Limits(ctypes.Structure):  # JOBOBJECT_EXTENDED_LIMIT_INFORMATION
        _fields_ = [
            ("PerProcessUserTimeLimit", wintypes.LARGE_INTEGER),
            ("PerJobUserTimeLimit", wintypes.LARGE_INTEGER),
            ("LimitFlags", wintypes.DWORD),
            ("MinimumWorkingSetSize", ctypes.c_size_t),
            ("MaximumWorkingSetSize", ctypes.c_size_t),
            ("ActiveProcessLimit", wintypes.DWORD),
            ("Affinity", ctypes.c_size_t),
            ("PriorityClass", wintypes.DWORD),
            ("SchedulingClass", wintypes.DWORD),
            ("IoInfo", ctypes.c_ulonglong * 6),
            ("ProcessMemoryLimit", ctypes.c_size_t),
            ("JobMemoryLimit", ctypes.c_size_t),
            ("PeakProcessMemoryUsed", ctypes.c_size_t),
            ("PeakJobMemoryUsed", ctypes.c_size_t),
        ]

    class _Accounting(ctypes.Structure):  # JOBOBJECT_BASIC_ACCOUNTING_INFORMATION
        _fields_ = [
            ("TotalUserTime", wintypes.LARGE_INTEGER),  # in 100 ns
            ("TotalKernelTime", wintypes.LARGE_INTEGER),
            ("ThisPeriodTotalUserTime", wintypes.LARGE_INTEGER),
            ("ThisPeriodTotalKernelTime", wintypes.LARGE_INTEGER),
            ("TotalPageFaultCount", wintypes.DWORD),
            ("TotalProcesses", wintypes.DWORD),
            ("ActiveProcesses", wintypes.DWORD),
            ("TotalTerminatedProcesses", wintypes.DWORD),
        ]

    _k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _k32.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
    _k32.CreateJobObjectW.restype = wintypes.HANDLE
    _k32.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    _k32.QueryInformationJobObject.argtypes = [
        wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD),
    ]
    _k32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    _k32.TerminateJobObject.argtypes = [wintypes.HANDLE, wintypes.UINT]
    _k32.CloseHandle.argtypes = [wintypes.HANDLE]
    _ntdll = ctypes.WinDLL("ntdll")
    _ntdll.NtResumeProcess.argtypes = [wintypes.HANDLE]
    _ntdll.NtResumeProcess.restype = ctypes.c_long

    class Job:
        """One job, holding the processes added to it and all they start."""

        def __init__(self) -> None:
            self._handle = _k32.CreateJobObjectW(None, None)
            if not self._handle:
                raise ctypes.WinError(ctypes.get_last_error())
            limits = _Limits(LimitFlags=LIMIT_BREAKAWAY_OK | LIMIT_JOB_MEMORY, JobMemoryLimit=NO_MEMORY_LIMIT)
            if not _k32.SetInformationJobObject(self._handle, EXTENDED_LIMITS, ctypes.byref(limits), ctypes.sizeof(limits)):
                raise ctypes.WinError(ctypes.get_last_error())

        def add(self, process_handle: int) -> None:
            if not _k32.AssignProcessToJobObject(self._handle, process_handle):
                raise ctypes.WinError(ctypes.get_last_error())

        def kill(self) -> bool:
            return bool(_k32.TerminateJobObject(self._handle, 1))

        def usage(self) -> tuple[int, float] | None:
            limits, used = _Limits(), _Accounting()
            for kind, into in ((EXTENDED_LIMITS, limits), (ACCOUNTING, used)):
                if not _k32.QueryInformationJobObject(self._handle, kind, ctypes.byref(into), ctypes.sizeof(into), None):
                    return None
            return int(limits.PeakJobMemoryUsed), (used.TotalUserTime + used.TotalKernelTime) / 1e7

        def __del__(self, _close: Any = _k32.CloseHandle) -> None:
            if getattr(self, "_handle", None):
                _close(self._handle)
                self._handle = None

    def popen(args: list[str], *, creationflags: int = 0, **kw: Any) -> "subprocess.Popen[bytes]":
        """``subprocess.Popen`` in a job of its own, for ``kill``. The process
        starts suspended, so it cannot start a child before it is in the job.
        Where Windows refuses the job, the process runs without one."""
        proc = subprocess.Popen(args, creationflags=creationflags | CREATE_SUSPENDED, **kw)
        handle = int(proc._handle)  # type: ignore[attr-defined]
        try:
            job = Job()
            job.add(handle)
            proc._exuvia_job = job  # type: ignore[attr-defined]
        except OSError:
            pass
        if _ntdll.NtResumeProcess(handle) < 0:  # NTSTATUS: negative is an error
            proc.kill()
            raise OSError("Windows did not let the runner's process start")
        return proc


def kill(proc: "subprocess.Popen[bytes]") -> bool:
    """End everything in the job ``popen`` put ``proc`` in, also when
    ``proc`` itself has ended. False when it has none."""
    job = getattr(proc, "_exuvia_job", None)
    return job is not None and job.kill()


def usage(proc: "subprocess.Popen[bytes]") -> tuple[int, float] | None:
    """The most bytes of memory the processes in ``proc``'s job have had at
    once, and the seconds of CPU time they have used. None when it has none."""
    job = getattr(proc, "_exuvia_job", None)
    return job.usage() if job is not None else None
