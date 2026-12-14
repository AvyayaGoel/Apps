"""Real Notepad driver (spec section 4, Stage 4) - Test 5: modern first.

Test 4 launched ``system32\\notepad.exe`` - the old classic editor. This
machine also has the **modern tabbed Notepad** (Store package
``Microsoft.WindowsNotepad``, and it is the default ``.txt`` handler).
Test 5's driver therefore prefers the modern app:

1. if the default ``.txt`` handler is the modern Notepad, opening the
   file with the shell association opens it as a tab there;
2. else launch the modern app by its AppID (``shell:AppsFolder\\...``)
   and open the file with Ctrl+O;
3. only if no modern Notepad is found, fall back to the classic
   ``system32\\notepad.exe`` (window found by pid, as in Test 4).

Directly executing the packaged exe is denied by Windows (verified), and
COM activation was not usable here either - hence the association /
AppID routes above. Typing itself is unchanged: foreground the window,
Ctrl+A, synthetic keystrokes, Ctrl+S, then **verify by reading the file
back from disk**. Two safety properties matter with the modern
single-instance app:

* Mira only types after checking the foreground window's title shows
  *our* file - she can never type into a tab you already had open.
* When the window already existed (your session), Mira closes only her
  own tab (Ctrl+W) afterwards and leaves your Notepad exactly as it was;
  a window she started herself is closed whole.

Limits unchanged from Test 4: shared desktop (focus for a few seconds,
previous foreground restored), ``VkKeyScanW`` layout-dependent ASCII
typing, no independent workspace/session (that needs a VM - spec 4.1).
The driver performs no permission checks; callers gate it through the
enforcer (``computer_operate``) first (see mira.core).
"""

from __future__ import annotations

import ctypes
import os
import subprocess
import time

VK_CONTROL = 0x11
VK_RETURN = 0x0D
VK_SPACE = 0x20
VK_SHIFT = 0x10
KEYEVENTF_KEYUP = 0x0002
WM_CLOSE = 0x0010

_user32 = None
_appid_cache = None
_appid_tried = False


def _u():
    global _user32
    if _user32 is None:
        _user32 = ctypes.windll.user32
        _user32.VkKeyScanW.restype = ctypes.c_short
        _user32.GetWindowThreadProcessId.argtypes = [ctypes.c_void_p,
                                                     ctypes.POINTER(ctypes.c_ulong)]
        _user32.GetForegroundWindow.restype = ctypes.c_void_p
    return _user32


# --------------------------------------------------------------------------
# which Notepad flavours exist here?
# --------------------------------------------------------------------------

def _txt_default_handler():
    """(ProgId, open-command) for .txt from the user choice, or (None,None)."""
    try:
        import winreg
        with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                r"Software\Microsoft\Windows\CurrentVersion\Explorer"
                r"\FileExts\.txt\UserChoice") as k:
            progid = winreg.QueryValueEx(k, "ProgId")[0]
        with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT,
                            progid + r"\shell\open\command") as k:
            cmd = winreg.QueryValueEx(k, None)[0]
        return progid, cmd
    except Exception:
        return None, None


def _modern_appid():
    """AppUserModelId of the installed modern Notepad, or None (cached)."""
    global _appid_cache, _appid_tried
    if _appid_tried:
        return _appid_cache
    _appid_tried = True
    script = ("Get-StartApps | Where-Object { $_.Name -eq 'Notepad' } | "
              "Select-Object -First 1 | ForEach-Object { $_.AppID }")
    try:
        proc = subprocess.run(["powershell", "-NoProfile", "-Command", script],
                              capture_output=True, text=True, timeout=30)
        appid = proc.stdout.strip()
        if appid:
            _appid_cache = appid
            return appid
    except Exception:
        pass
    return None


def notepad_info():
    progid, cmd = _txt_default_handler()
    default_modern = bool(cmd) and "windowsnotepad" in cmd.lower() \
                     and "notepad.exe" in cmd.lower()
    appid = _modern_appid()
    classic_exe = r"C:\Windows\System32\notepad.exe"
    return {
        "txt_default_is_modern": default_modern,
        "txt_default_prog_id": progid,
        "modern_app_id": appid,
        "modern_package_exe": cmd.strip('"') if default_modern else None,
        "classic_exe": classic_exe if os.path.exists(classic_exe) else None,
        "preferred": "modern" if (default_modern or appid) else "classic",
    }


# --------------------------------------------------------------------------
# window finding (works for both flavours; modern is single-instance)
# --------------------------------------------------------------------------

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


def _notepad_windows():
    """All top-level Notepad windows: [(hwnd, title, pid)]."""
    u = _u()
    out = []

    def cb(hwnd, _l):
        cls = ctypes.create_unicode_buffer(256)
        u.GetClassNameW(hwnd, cls, 256)
        if cls.value != "Notepad":
            return True
        title = ctypes.create_unicode_buffer(512)
        u.GetWindowTextW(hwnd, title, 512)
        pid = ctypes.c_ulong(0)
        u.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        out.append((hwnd, title.value.strip(), int(pid.value)))
        return True

    CB = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
    u.EnumWindows(CB(cb), 0)
    return out


def _wait_for_title_window(basename, timeout=15.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        for hwnd, title, pid in _notepad_windows():
            if basename.lower() in title.lower():
                return hwnd, pid, title
        time.sleep(0.1)
    return None, None, ""


# --------------------------------------------------------------------------
# keyboard helpers
# --------------------------------------------------------------------------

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


def _foreground(hwnd):
    """Bring a window to the foreground, working around Windows'
    foreground lock (AttachThreadInput to the current foreground thread)."""
    u = _u()
    k32 = ctypes.windll.kernel32
    for _attempt in range(6):
        u.ShowWindow(hwnd, 9)  # SW_RESTORE
        u.BringWindowToTop(hwnd)
        u.SetForegroundWindow(hwnd)
        time.sleep(0.15)
        if u.GetForegroundWindow() == hwnd:
            return True
        fg = u.GetForegroundWindow()
        cur_tid = k32.GetCurrentThreadId()
        fg_tid = u.GetWindowThreadProcessId(fg, None) if fg else 0
        if fg and fg_tid and fg_tid != cur_tid:
            try:
                u.AttachThreadInput(cur_tid, fg_tid, True)
                u.SetForegroundWindow(hwnd)
                u.SetActiveWindow(hwnd)
                u.AttachThreadInput(cur_tid, fg_tid, False)
            except Exception:
                pass
        u.keybd_event(0x12, 0, 0, 0)  # Alt tap releases the foreground lock
        u.keybd_event(0x12, 0, KEYEVENTF_KEYUP, 0)
        u.SetForegroundWindow(hwnd)
        time.sleep(0.2)
        if u.GetForegroundWindow() == hwnd:
            return True
    return u.GetForegroundWindow() == hwnd


def _type_and_save(hwnd, text):
    u = _u()
    if not _foreground(hwnd):
        raise RuntimeError("could not foreground Notepad window")
    _chord(u, ord("A"))
    _type_text(u, text)
    _chord(u, ord("S"))
    time.sleep(0.6)


def _title_of(hwnd):
    u = _u()
    buf = ctypes.create_unicode_buffer(512)
    u.GetWindowTextW(hwnd, buf, 512)
    return buf.value.strip()


def _verify_title(hwnd, basename):
    """Refuse to type unless OUR file's tab/window is the active one."""
    return basename.lower() in _title_of(hwnd).lower()


# --------------------------------------------------------------------------
# launching a file (modern preferred)
# --------------------------------------------------------------------------

def _launch_file(path):
    """Open `path` in Notepad. Returns dict(mode, hwnd, pid, reused).

    mode is 'modern' or 'classic'. Raises RuntimeError if no window
    showing our file appears.
    """
    basename = os.path.basename(path)
    pre_existing = {h for h, _t, _p in _notepad_windows()}
    info = notepad_info()

    # 1) default .txt handler is the modern Notepad -> shell opens our tab
    if info["txt_default_is_modern"]:
        os.startfile(path)  # noqa: S606 - user's own default handler
        hwnd, pid, _title = _wait_for_title_window(basename)
        if hwnd:
            return {"mode": "modern", "hwnd": hwnd, "pid": pid,
                    "reused": hwnd in pre_existing, "via": "default_handler"}

    # 2) modern app by AppID + Ctrl+O
    appid = info["modern_app_id"]
    if appid:
        os.startfile(f"shell:AppsFolder\\{appid}")
        deadline = time.time() + 15
        hwnd = None
        while time.time() < deadline:
            wins = _notepad_windows()
            if wins:
                hwnd = wins[0][0]
                break
            time.sleep(0.15)
        if hwnd:
            pid = next((p for h, _t, p in _notepad_windows() if h == hwnd), None)
            if basename.lower() not in _title_of(hwnd).lower():
                # open our file in the modern editor via its Open dialog
                if _foreground(hwnd):
                    u = _u()
                    _chord(u, ord("O"))
                    time.sleep(1.2)
                    _type_text(u, path)
                    time.sleep(0.3)
                    _key(u, VK_RETURN)
                    _key(u, VK_RETURN, True)
                    time.sleep(1.0)
                    hwnd2, pid2, _t = _wait_for_title_window(basename, timeout=8)
                    if hwnd2:
                        return {"mode": "modern", "hwnd": hwnd2,
                                "pid": pid2 or pid,
                                "reused": hwnd2 in pre_existing,
                                "via": "appid_ctrl_o"}

    # 3) classic fallback: system32 notepad.exe, window by pid
    exe = info["classic_exe"] or "notepad.exe"
    proc = subprocess.Popen([exe, path])
    deadline = time.time() + 15
    while time.time() < deadline:
        hwnd = _find_notepad_window(proc.pid)
        if hwnd:
            return {"mode": "classic", "hwnd": hwnd, "pid": proc.pid,
                    "reused": False, "via": "classic_exe", "proc": proc}
        if proc.poll() is not None:
            break
        time.sleep(0.1)
    raise RuntimeError("could not open file in Notepad (no matching window)")


def _cleanup_after_write(hwnd, mode, reused, basename):
    """Close only what Mira opened: her tab (modern, reused window) or
    her whole window (fresh window she started)."""
    u = _u()
    try:
        if mode == "modern" and reused:
            if _verify_title(hwnd, basename) and _foreground(hwnd):
                _chord(u, ord("W"))  # close our tab only, leave the user's session
            return
        u.SendMessageW(hwnd, WM_CLOSE, 0, 0)
    except Exception:
        pass


# --------------------------------------------------------------------------
# public API (same shapes as Test 4, plus flavour info)
# --------------------------------------------------------------------------

def open_notepad(path, timeout=15.0):
    """Open `path` in Notepad (modern preferred) and LEAVE it open."""
    path = os.path.abspath(path)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    if not os.path.exists(path):
        open(path, "w", encoding="utf-8").close()
    launched = _launch_file(path)
    _foreground(launched["hwnd"])
    return {"path": path, "pid": launched["pid"], "hwnd": launched["hwnd"],
            "flavour": launched["mode"], "via": launched.get("via"),
            "reused_window": launched["reused"]}


def close_notepad(pid, path=None, reused_window=False):
    """Close what Mira opened: her tab if the window was reused (modern
    single-instance), else her window. True if something closed."""
    u = _u()
    if path:
        basename = os.path.basename(path)
        hwnd, _pid, _t = _wait_for_title_window(basename, timeout=2)
        if hwnd:
            if reused_window:
                if _verify_title(hwnd, basename) and _foreground(hwnd):
                    _chord(u, ord("W"))
                    time.sleep(0.5)
                    return basename.lower() not in _title_of(hwnd).lower()
                return False
            u.SendMessageW(hwnd, WM_CLOSE, 0, 0)
            time.sleep(0.5)
            return _wait_for_title_window(basename, timeout=1)[0] is None
    if pid:
        hwnd = _find_notepad_window(pid)
        if hwnd:
            u.SendMessageW(hwnd, WM_CLOSE, 0, 0)
            time.sleep(0.5)
            return _find_notepad_window(pid) is None
    return False


def _flavour_of_window(hwnd):
    """'modern' if the window's process is the Store Notepad, else 'classic'."""
    u = _u()
    pid = ctypes.c_ulong(0)
    u.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    try:
        k32 = ctypes.windll.kernel32
        k32.OpenProcess.restype = ctypes.c_void_p
        handle = k32.OpenProcess(0x1000, False, pid.value)
        if handle:
            buf = ctypes.create_unicode_buffer(1024)
            size = ctypes.c_ulong(1024)
            ok = k32.QueryFullProcessImageNameW(handle, 0, buf,
                                                ctypes.byref(size))
            k32.CloseHandle(handle)
            if ok and "windowsapps" in buf.value.lower() \
                    and "notepad" in buf.value.lower():
                return "modern"
    except Exception:
        pass
    return "classic"


def write_into_open_notepad(pid, path, text):
    """Type `text` into the already-open Notepad for `path`, save, verify.
    Finds the window by title first (modern is single-instance), then pid.
    Refuses to type unless our file's window/tab is active."""
    basename = os.path.basename(path)
    hwnd, wpid, _t = _wait_for_title_window(basename, timeout=2)
    if not hwnd and pid:
        hwnd = _find_notepad_window(pid)
        wpid = pid
    if not hwnd:
        raise RuntimeError("no Notepad window showing this file")
    if not _verify_title(hwnd, basename):
        raise RuntimeError("refusing to type: Notepad is not showing this file")
    _type_and_save(hwnd, text)
    on_disk = open(path, encoding="utf-8-sig").read()
    verified = on_disk.replace("\r\n", "\n") == text.replace("\r\n", "\n")
    return {"path": os.path.abspath(path), "verified": verified,
            "pid": wpid, "hwnd": hwnd, "flavour": _flavour_of_window(hwnd)}


def write_in_notepad(path, text, timeout=15.0):
    """Open `path` (modern Notepad preferred), replace content, save,
    verify on disk, then tidy up only what Mira opened."""
    u = _u()
    path = os.path.abspath(path)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    if not os.path.exists(path):
        open(path, "w", encoding="utf-8").close()
    basename = os.path.basename(path)
    prev_fg = u.GetForegroundWindow()
    launched = _launch_file(path)
    hwnd = launched["hwnd"]
    verified = False
    try:
        if not _verify_title(hwnd, basename):
            raise RuntimeError(
                "refusing to type: Notepad is not showing this file "
                f"(active title: {_title_of(hwnd)!r})")
        _type_and_save(hwnd, text)
        on_disk = open(path, encoding="utf-8-sig").read()
        verified = on_disk.replace("\r\n", "\n") == text.replace("\r\n", "\n")
    finally:
        _cleanup_after_write(hwnd, launched["mode"], launched["reused"],
                             basename)
        proc = launched.get("proc")
        if proc is not None:
            try:
                proc.wait(timeout=3)
            except Exception:
                proc.terminate()
        if prev_fg and u.IsWindow(prev_fg):
            try:
                u.SetForegroundWindow(prev_fg)
            except Exception:
                pass
    return {"path": path, "verified": verified, "pid": launched["pid"],
            "flavour": launched["mode"], "via": launched.get("via"),
            "reused_window": launched["reused"]}
