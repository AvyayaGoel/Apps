"""Measure our own footprint (spec 3.2, Experiment E).

Windows: psapi.GetProcessMemoryInfo via ctypes (stdlib only).
Other platforms: fall back to resource.getrusage.
"""

from __future__ import annotations

import ctypes
import os
import sys
import time


def process_rss_bytes(pid=None):
    pid = pid or os.getpid()
    if sys.platform.startswith("win"):
        # PROCESS_MEMORY_COUNTERS is 72 bytes: cb, faults, then 8 size_t fields
        # (peak/current working set, 4 quota counters, pagefile, peak pagefile).
        class PMC(ctypes.Structure):
            _fields_ = [("cb", ctypes.c_ulong), ("page_faults", ctypes.c_ulong),
                        ("peak_ws", ctypes.c_size_t), ("ws", ctypes.c_size_t),
                        ("q_peak_paged", ctypes.c_size_t), ("q_paged", ctypes.c_size_t),
                        ("q_peak_nonpaged", ctypes.c_size_t),
                        ("q_nonpaged", ctypes.c_size_t),
                        ("pagefile", ctypes.c_size_t),
                        ("peak_pagefile", ctypes.c_size_t)]

        counters = PMC()
        counters.cb = ctypes.sizeof(PMC)
        handle = ctypes.windll.kernel32.OpenProcess(0x1000, False, pid)
        if not handle:
            return None
        try:
            ok = ctypes.windll.psapi.GetProcessMemoryInfo(
                handle, ctypes.byref(counters), counters.cb)
            return counters.ws if ok else None
        finally:
            ctypes.windll.kernel32.CloseHandle(handle)
    try:
        import resource
        return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * 1024
    except Exception:
        return None


def rss_mb(pid=None):
    b = process_rss_bytes(pid)
    return None if b is None else b / (1024 * 1024)


def measure_idle_mb(seconds=3.0):
    """Sample RSS over a quiet window and return (avg_mb, peak_mb)."""
    samples = []
    end = time.time() + seconds
    while time.time() < end:
        v = rss_mb()
        if v is not None:
            samples.append(v)
        time.sleep(0.25)
    if not samples:
        return None, None
    return sum(samples) / len(samples), max(samples)
