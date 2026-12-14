"""Real-application driver: operates Windows Notepad (spec section 4, Stage 4).

This is the first *real* (non-simulated) application Mira operates in
Test 4. How it works, honestly:

* launches ``notepad.exe`` on a sandbox file via subprocess;
* finds that process's ``Notepad`` window with Win32 enumeration
  (``ctypes`` - stdlib only, no pyautogui/win32 packages needed);
* brings it to the foreground, selects all, **types** the text with
  synthetic keystrokes (``keybd_event`` + ``VkKeyScanW``), Ctrl+S to save;
* **verifies** by reading the file back from disk and comparing;
* closes Notepad and restores the previously-foreground window.

Limits, stated plainly (spec 4.1): this uses the *shared* interactive
desktop, so Notepad takes focus for a few seconds. It does NOT give Mira
an independent workspace/session - that needs a VM or a second Windows
session (Test 3 README), which this machine (Windows 11 Home) supports
only via a VM. Typing is ASCII-oriented (``VkKeyScanW``); other layouts
will mistype some characters, which is exactly why the read-back
verification can report failure instead of claiming success.

The driver itself performs no permission checks: callers must gate it
through the enforcer (``computer_operate``) first (see mira.core).
"""

from __future__ import annotations

import ctypes
import os
import subprocess
import time

VK_CONTROL = 0x11
VK_MENU = 0x12
VK_RETURN = 0x0D
VK_SPACE = 0x20
VK_SHIFT = 0x10
KEYEVENTF_KEYUP = 0x0002
WM_CLOSE = 0x0010

_user32 = None


def _u():
    global _user32
    if _user32 is None:
        _user32 = ctypes.windll.user32
        _user32.VkKeyScanW.restype = ctypes.c_short
        _user32.GetWindowThreadProcessId.argtypes = [ctypes.c_void_p,
                                                     ctypes.POINTER(ctypes.c_ulong)]
    return _user32


def _find_notepad_window(pid):
    u = _u()
    found = []

    def cb(hwnd, _l):
        p = ctypes.c_ulong(0)
        u.GetWindowThreadProcessId(hwnd, ctypes.byref(p))
        if p.value == pid:
            cls = ctypes.create_unicode_buffer(256)
            u.GetClassNameW(hwnd, cls, 256)
            if cls.value == "Notepad":
                found.append(hwnd)
        return True

    CB = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
    u.EnumWindows(CB(cb), 0)
    return found[0] if found else None


def _key(u, vk, up=False):
    u.keybd_event(vk, 0, KEYEVENTF_KEYUP if up else 0, 0)
    time.sleep(0.03)


def _chord(u, vk):
    _key(u, VK_CONTROL)
    _key(u, vk)
    _key(u, vk, True)
    _key(u, VK_CONTROL, True)
    time.sleep(0.25)


def _type_text(u, text):
    for ch in text:
        if ch == "\n":
            _key(u, VK_RETURN)
            _key(u, VK_RETURN, True)
            continue
        if ch == " ":
            _key(u, VK_SPACE)
            _key(u, VK_SPACE, True)
            continue
        code = u.VkKeyScanW(ord(ch))
        if code == -1:
            continue  # unmappable on this layout; verification will catch it
        vk = code & 0xFF
        shift = (code >> 8) & 1
        if shift:
            _key(u, VK_SHIFT)
        _key(u, vk)
        _key(u, vk, True)
        if shift:
            _key(u, VK_SHIFT, True)


def _wait_for_window(proc, timeout=15.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        hwnd = _find_notepad_window(proc.pid)
        if hwnd:
            return hwnd
        if proc.poll() is not None:
            raise RuntimeError(f"notepad exited early rc={proc.poll()}")
        time.sleep(0.1)
    raise RuntimeError("could not find Notepad window")


def _type_and_save(hwnd, text):
    u = _u()
    u.ShowWindow(hwnd, 9)  # SW_RESTORE
    u.SetForegroundWindow(hwnd)
    time.sleep(0.4)
    if u.GetForegroundWindow() != hwnd:
        raise RuntimeError("could not foreground Notepad window")
    _chord(u, ord("A"))
    _type_text(u, text)
    _chord(u, ord("S"))
    time.sleep(0.6)


def open_notepad(path, timeout=15.0):
    """Open Notepad on `path` and LEAVE it open (returns pid).

    The caller (Mira) remembers the pid and can write into / close it
    later. Creates the file if needed, like write_in_notepad.
    """
    path = os.path.abspath(path)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    if not os.path.exists(path):
        open(path, "w", encoding="utf-8").close()
    proc = subprocess.Popen(["notepad.exe", path])
    try:
        hwnd = _wait_for_window(proc, timeout)
    except Exception:
        proc.terminate()
        raise
    u = _u()
    u.ShowWindow(hwnd, 9)
    u.SetForegroundWindow(hwnd)
    return {"path": path, "pid": proc.pid, "hwnd": hwnd}


def close_notepad(pid):
    """Close the Notepad window belonging to `pid`. True if it closed."""
    u = _u()
    hwnd = _find_notepad_window(pid)
    if hwnd:
        u.SendMessageW(hwnd, WM_CLOSE, 0, 0)
        time.sleep(0.5)
        if _find_notepad_window(pid):
            return False
        return True
    return False


def write_into_open_notepad(pid, path, text):
    """Type `text` into an already-open Notepad (by pid), save, verify."""
    hwnd = _find_notepad_window(pid)
    if not hwnd:
        raise RuntimeError(f"no Notepad window for pid {pid}")
    _type_and_save(hwnd, text)
    on_disk = open(path, encoding="utf-8-sig").read()
    verified = on_disk.replace("\r\n", "\n") == text.replace("\r\n", "\n")
    return {"path": os.path.abspath(path), "verified": verified, "pid": pid}


def write_in_notepad(path, text, timeout=15.0):
    """Type `text` into Notepad opened on `path`, save, verify on disk.

    Returns dict with verified: bool. Raises RuntimeError on driver failure.
    Assumes the caller already obtained permission.
    """
    u = _u()
    path = os.path.abspath(path)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    if not os.path.exists(path):
        open(path, "w", encoding="utf-8").close()

    prev_fg = u.GetForegroundWindow()
    proc = subprocess.Popen(["notepad.exe", path])
    try:
        hwnd = _wait_for_window(proc, timeout)
    except Exception:
        proc.terminate()
        raise

    verified = False
    try:
        _type_and_save(hwnd, text)
        on_disk = open(path, encoding="utf-8-sig").read()
        verified = on_disk.replace("\r\n", "\n") == text.replace("\r\n", "\n")
    finally:
        try:
            u.SendMessageW(hwnd, WM_CLOSE, 0, 0)
        except Exception:
            pass
        try:
            proc.wait(timeout=3)
        except Exception:
            proc.terminate()
        if prev_fg and u.IsWindow(prev_fg):
            try:
                u.SetForegroundWindow(prev_fg)
            except Exception:
                pass
    return {"path": path, "verified": verified, "pid": proc.pid}
