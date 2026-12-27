"""Windows job objects: the parser process's memory cap and clean-up.

Linux and macOS limit the parser process with rlimits and watch its resident
size. Windows has neither, so the same is done with a job object (a hard cap on
committed memory) and the working set size. Only call these on Windows.
"""
from __future__ import annotations

import ctypes
import functools
import logging
from ctypes import wintypes
from typing import Optional

logger = logging.getLogger(__name__)

_LIMIT_PROCESS_MEMORY = 0x00000100
# A crashing parser ends at once instead of waiting on the Windows error dialog.
_LIMIT_DIE_ON_UNHANDLED_EXCEPTION = 0x00000400
_LIMIT_KILL_ON_JOB_CLOSE = 0x00002000
_EXTENDED_LIMIT_INFORMATION = 9
# Fixed width: wintypes.DWORD has a different size outside Windows, where the layout is tested.
_DWORD = ctypes.c_uint32


class _BasicLimits(ctypes.Structure):
    _fields_ = [
        ("PerProcessUserTimeLimit", ctypes.c_longlong),
        ("PerJobUserTimeLimit", ctypes.c_longlong),
        ("LimitFlags", _DWORD),
        ("MinimumWorkingSetSize", ctypes.c_size_t),
        ("MaximumWorkingSetSize", ctypes.c_size_t),
        ("ActiveProcessLimit", _DWORD),
        ("Affinity", ctypes.c_size_t),
        ("PriorityClass", _DWORD),
        ("SchedulingClass", _DWORD),
    ]


class _IoCounters(ctypes.Structure):
    _fields_ = [
        (name, ctypes.c_ulonglong)
        for name in (
            "ReadOperationCount", "WriteOperationCount", "OtherOperationCount",
            "ReadTransferCount", "WriteTransferCount", "OtherTransferCount",
        )
    ]


class _ExtendedLimits(ctypes.Structure):
    _fields_ = [
        ("BasicLimitInformation", _BasicLimits),
        ("IoInfo", _IoCounters),
        ("ProcessMemoryLimit", ctypes.c_size_t),
        ("JobMemoryLimit", ctypes.c_size_t),
        ("PeakProcessMemoryUsed", ctypes.c_size_t),
        ("PeakJobMemoryUsed", ctypes.c_size_t),
    ]


class _MemoryCounters(ctypes.Structure):
    _fields_ = [("cb", _DWORD), ("PageFaultCount", _DWORD)] + [
        (name, ctypes.c_size_t)
        for name in (
            "PeakWorkingSetSize", "WorkingSetSize", "QuotaPeakPagedPoolUsage", "QuotaPagedPoolUsage",
            "QuotaPeakNonPagedPoolUsage", "QuotaNonPagedPoolUsage", "PagefileUsage", "PeakPagefileUsage",
        )
    ]


@functools.lru_cache(maxsize=None)
def _kernel32():
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
    k.CreateJobObjectW.restype = wintypes.HANDLE
    k.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    k.SetInformationJobObject.restype = wintypes.BOOL
    k.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    k.AssignProcessToJobObject.restype = wintypes.BOOL
    k.CloseHandle.argtypes = [wintypes.HANDLE]
    k.CloseHandle.restype = wintypes.BOOL
    k.K32GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD]
    k.K32GetProcessMemoryInfo.restype = wintypes.BOOL
    return k


def limit_process(process_handle: int, memory_bytes: int) -> Optional[int]:
    """Put a process into a new job that caps its committed memory and ends it when the job closes.

    Returns the job handle, or None when Windows refuses; the caller's working
    set watch still applies then.
    """
    kernel32 = _kernel32()
    job = kernel32.CreateJobObjectW(None, None)
    if not job:
        logger.warning("Could not create a job for the parser process (Windows error %s)", ctypes.get_last_error())
        return None
    info = _ExtendedLimits()
    info.BasicLimitInformation.LimitFlags = (
        _LIMIT_PROCESS_MEMORY | _LIMIT_DIE_ON_UNHANDLED_EXCEPTION | _LIMIT_KILL_ON_JOB_CLOSE
    )
    info.ProcessMemoryLimit = memory_bytes
    if not (
        kernel32.SetInformationJobObject(job, _EXTENDED_LIMIT_INFORMATION, ctypes.byref(info), ctypes.sizeof(info))
        and kernel32.AssignProcessToJobObject(job, process_handle)
    ):
        logger.warning("Could not limit the parser process (Windows error %s)", ctypes.get_last_error())
        kernel32.CloseHandle(job)
        return None
    return job


def working_set(process_handle: int) -> Optional[int]:
    """Physical memory in use by a process, or None when it cannot be read."""
    counters = _MemoryCounters()
    counters.cb = ctypes.sizeof(counters)
    if not _kernel32().K32GetProcessMemoryInfo(process_handle, ctypes.byref(counters), counters.cb):
        return None
    return counters.WorkingSetSize


def close_job(job: int) -> None:
    _kernel32().CloseHandle(job)
