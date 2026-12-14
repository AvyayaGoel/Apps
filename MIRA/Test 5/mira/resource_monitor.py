"""Process memory measurement (spec 3.2 / Experiment E). Windows psapi."""

from __future__ import annotations

import ctypes
import os


class _PMC(ctypes.Structure):
    _fields_ = [("cb", ctypes.c_ulong), ("PageFaultCount", ctypes.c_ulong),
                ("PeakWorkingSetSize", ctypes.c_size_t),
                ("WorkingSetSize", ctypes.c_size_t),
                ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                ("PagefileUsage", ctypes.c_size_t),
                ("PeakPagefileUsage", ctypes.c_size_t)]


def rss_mb(pid=None):
    """Current working set in MB for this process (or pid). None if unknown."""
    try:
        psapi = ctypes.windll.psapi
        kernel32 = ctypes.windll.kernel32
        kernel32.GetCurrentProcess.restype = ctypes.c_void_p
        psapi.GetProcessMemoryInfo.argtypes = [ctypes.c_void_p,
                                               ctypes.POINTER(_PMC),
                                               ctypes.c_ulong]
        handle = kernel32.GetCurrentProcess() if pid is None else \
            kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_INFORMATION
        if not handle:
            return None
        pmc = _PMC()
        pmc.cb = ctypes.sizeof(_PMC)
        ok = psapi.GetProcessMemoryInfo(handle, ctypes.byref(pmc),
                                        ctypes.sizeof(_PMC))
        if pid is not None:
            kernel32.CloseHandle(handle)
        return pmc.WorkingSetSize / (1024 * 1024) if ok else None
    except Exception:
        return None


def disk_mb(path):
    total = 0
    for dirpath, _, files in os.walk(path):
        for f in files:
            try:
                total += os.path.getsize(os.path.join(dirpath, f))
            except OSError:
                pass
    return total / (1024 * 1024)
