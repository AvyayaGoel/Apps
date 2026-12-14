"""Discovering the user's space (Test 5, spec sections 4.2, 6.4, 14G).

Mira should respond to *what the user is doing*, which means looking —
with permission, on demand, and cheaply. This module is the observer:

* **foreground app/window** (Win32) - what you're in right now;
* **open windows** (titles + owning process names) - your current context;
* **folders you're allowed to show her** - file counts, recent files,
  kinds of things (code projects, documents, downloads) per root;
* **clock/idle context** - time of day, seconds since last input.

What it deliberately is NOT: a background watcher. There is no polling
loop and no screenshot pipeline here - a snapshot is taken when the user
talks or asks ("what am I working on?"), foreground queries are single
Win32 calls, and folder scans are shallow and capped. Permission gating
(screen_observe for windows, file_read per root for folders) is done by
the caller in core.py through the enforcer; this module only observes
what it is told it may. Blocked areas are reported as blocked, never
silently skipped over.

Inference about the user lives in profile.py and is always labelled
inferred-with-confidence, never stated-as-fact.
"""

from __future__ import annotations

import ctypes
import getpass
import os
import socket
import time
from collections import Counter
from datetime import datetime

MAX_FILES_PER_ROOT = 400


def _user32():
    u = ctypes.windll.user32
    u.GetWindowThreadProcessId.argtypes = [ctypes.c_void_p,
                                           ctypes.POINTER(ctypes.c_ulong)]
    u.GetForegroundWindow.restype = ctypes.c_void_p
    return u


def _window_title(hwnd):
    u = _user32()
    buf = ctypes.create_unicode_buffer(512)
    u.GetWindowTextW(hwnd, buf, 512)
    return buf.value.strip()


def _process_name(pid):
    """Best-effort exe name for a pid via psapi (stdlib ctypes)."""
    try:
        k32 = ctypes.windll.kernel32
        psapi = ctypes.windll.psapi
        k32.OpenProcess.restype = ctypes.c_void_p
        handle = k32.OpenProcess(0x1000, False, pid)  # QUERY_INFORMATION
        if not handle:
            return ""
        buf = ctypes.create_unicode_buffer(512)
        size = ctypes.c_ulong(512)
        # NOTE: QueryFullProcessImageNameW is a kernel32 export, not psapi
        ok = kernel32.QueryFullProcessImageNameW(handle, 0, buf,
                                                 ctypes.byref(size))
        k32.CloseHandle(handle)
        if ok:
            return os.path.basename(buf.value)
    except Exception:
        pass
    return ""


def foreground_window():
    u = _user32()
    hwnd = u.GetForegroundWindow()
    if not hwnd:
        return {"app": "", "title": "", "pid": 0}
    pid = ctypes.c_ulong(0)
    u.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return {"app": _process_name(pid.value), "title": _window_title(hwnd),
            "pid": int(pid.value)}


def open_windows(limit=25):
    u = _user32()
    out = []
    seen_pids = set()

    def cb(hwnd, _l):
        if not u.IsWindowVisible(hwnd):
            return True
        title = _window_title(hwnd)
        if not title:
            return True
        pid = ctypes.c_ulong(0)
        u.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if pid.value in seen_pids:
            return True
        seen_pids.add(pid.value)
        out.append({"title": title[:120], "app": _process_name(pid.value),
                    "pid": int(pid.value)})
        return len(out) < limit

    CB = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
    u.EnumWindows(CB(cb), 0)
    return out


def idle_seconds():
    """Seconds since last keyboard/mouse input (GetLastInputInfo)."""
    try:
        u = _user32()

        class LASTINPUTINFO(ctypes.Structure):
            _fields_ = [("cbSize", ctypes.c_ulong),
                        ("dwTime", ctypes.c_ulong)]

        info = LASTINPUTINFO()
        info.cbSize = ctypes.sizeof(info)
        if u.GetLastInputInfo(ctypes.byref(info)):
            tick = ctypes.windll.kernel32.GetTickCount()
            return max(0, (tick - info.dwTime) // 1000)
    except Exception:
        pass
    return None


_FILE_KINDS = {
    ".py": "code", ".js": "code", ".ts": "code", ".java": "code",
    ".c": "code", ".cpp": "code", ".cs": "code", ".html": "code",
    ".docx": "document", ".pdf": "document", ".txt": "document",
    ".md": "document", ".odt": "document", ".rtf": "document",
    ".xlsx": "spreadsheet", ".csv": "spreadsheet",
    ".pptx": "slides", ".odp": "slides",
    ".png": "image", ".jpg": "image", ".jpeg": "image", ".gif": "image",
    ".mp3": "audio", ".wav": "audio",
    ".mp4": "video", ".mkv": "video",
    ".zip": "archive", ".rar": "archive", ".7z": "archive",
    ".exe": "program",
}


def scan_root(root, recent_n=8):
    """Shallow, capped summary of one folder tree (2 levels)."""
    summary = {"root": root, "exists": os.path.isdir(root),
               "file_count": 0, "kinds": {}, "recent": [],
               "top_folders": []}
    if not summary["exists"]:
        return summary
    kinds = Counter()
    recent = []
    top = Counter()
    count = 0
    for dirpath, dirnames, filenames in os.walk(root):
        depth = dirpath[len(root):].count(os.sep)
        if depth > 2:
            dirnames[:] = []
            continue
        dirnames[:] = [d for d in dirnames
                       if d not in (".git", "__pycache__", "node_modules")]
        rel_top = os.path.relpath(dirpath, root).split(os.sep)[0]
        for f in filenames:
            count += 1
            if count > MAX_FILES_PER_ROOT:
                break
            ext = os.path.splitext(f)[1].lower()
            kinds[_FILE_KINDS.get(ext, "other")] += 1
            if rel_top and rel_top != ".":
                top[rel_top] += 1
            full = os.path.join(dirpath, f)
            try:
                recent.append((os.path.getmtime(full), full))
            except OSError:
                pass
        if count > MAX_FILES_PER_ROOT:
            break
    recent.sort(reverse=True)
    summary["file_count"] = count
    summary["kinds"] = dict(kinds.most_common())
    summary["recent"] = [p for _t, p in recent[:recent_n]]
    summary["top_folders"] = [f for f, _c in top.most_common(6)]
    return summary


def find_files(roots, query_tokens, limit=12):
    """Find files whose name/path contains the query tokens (allowed roots only)."""
    needles = [t.lower() for t in query_tokens if len(t) >= 3]
    if not needles:
        return []
    hits = []
    for root in roots:
        if not os.path.isdir(root):
            continue
        seen = 0
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = [d for d in dirnames
                           if d not in (".git", "__pycache__", "node_modules")]
            rel = os.path.relpath(dirpath, root)
            if rel.count(os.sep) > 4:
                dirnames[:] = []
                continue
            for f in filenames:
                seen += 1
                if seen > 3000:
                    break
                hay = f"{dirpath} {f}".lower()
                if all(n in hay for n in needles):
                    hits.append(os.path.join(dirpath, f))
                    if len(hits) >= limit:
                        return hits
    return hits


def take_snapshot(allowed_roots=(), windows=True):
    """One on-demand look at the user's space. Cheap; no polling."""
    now = datetime.now()
    snap = {
        "ts": time.time(),
        "when": now.strftime("%A %H:%M"),
        "hour": now.hour,
        "user": getpass.getuser(),
        "host": socket.gethostname(),
        "idle_seconds": idle_seconds(),
        "foreground": foreground_window() if windows else
        {"app": "", "title": "", "pid": 0},
        "windows": open_windows() if windows else [],
        "roots": [scan_root(r) for r in allowed_roots],
    }
    return snap


def friendly_app(exe_name):
    """'pycharm64.exe' -> 'PyCharm'; 'Spotify.exe' -> 'Spotify'."""
    if not exe_name:
        return ""
    name = exe_name
    for suffix in (".exe", ".EXE"):
        if name.lower().endswith(suffix):
            name = name[: -len(suffix)]
    pretty = {
        "pycharm64": "PyCharm", "code": "VS Code", "devenv": "Visual Studio",
        "chrome": "Chrome", "msedge": "Edge", "firefox": "Firefox",
        "spotify": "Spotify", "explorer": "File Explorer",
        "notepad": "Notepad", "calc": "Calculator", "mspaint": "Paint",
        "winword": "Word", "excel": "Excel", "powerpnt": "PowerPoint",
        "python": "Python", "terminal": "Terminal", "windowsterminal": "Terminal",
        "opencode": "OpenCode", "obsidian": "Obsidian",
    }
    return pretty.get(name.lower(), name)
