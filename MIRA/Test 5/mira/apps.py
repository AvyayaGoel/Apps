"""Generic installed-app discovery + launching (Test 5).

Test 4 could only open Notepad because only Notepad had a driver. Test 5
separates *finding* an app from *driving* it:

* **Discovery** scans, with no app-specific knowledge: Start-Menu
  shortcuts (user + system), the Windows ``App Paths`` registry keys,
  ``Get-StartApps`` (Store/UWP apps incl. Spotify, Calculator, Paint),
  and well-known executables on PATH. Results are cached in
  ``data/apps_cache.json``; ``refresh`` rescans.
* **Fuzzy matching** resolves what the user said ("spoti", "the calculator
  app", "visual studio") to a catalog entry, or reports ambiguity /
  not-found honestly instead of launching the wrong thing.
* **Launching** is generic: exe -> ``subprocess.Popen`` (pid known),
  shortcut / Store app -> ``os.startfile`` via the shell. Notepad is the
  one app with a richer driver (type + verify + save); opening it still
  goes through that driver in core.py, not this generic path.

Closing: by pid when known, else by finding the app's top-level window
(title match) and sending WM_CLOSE. All of this is gated by the enforcer
(``computer_operate``) in core.py before anything launches.
"""

from __future__ import annotations

import ctypes
import json
import os
import re
import shutil
import subprocess
import time
from dataclasses import asdict, dataclass

WM_CLOSE = 0x0010


@dataclass
class AppEntry:
    name: str  # display name, e.g. "Spotify"
    kind: str  # exe | shortcut | store
    target: str  # exe path | .lnk path | AppID
    source: str = ""  # where it was found

    @property
    def key(self):
        return _norm_name(self.name)


def _norm_name(name):
    return re.sub(r"[^a-z0-9]", "", name.lower().replace("microsoft ", ""))


# --------------------------------------------------------------------------
# discovery
# --------------------------------------------------------------------------

def _from_registry():
    entries = []
    try:
        import winreg
    except ImportError:
        return entries
    for root in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
        try:
            base = winreg.OpenKey(
                root, r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths")
        except OSError:
            continue
        with base:
            i = 0
            while True:
                try:
                    sub = winreg.EnumKey(base, i)
                except OSError:
                    break
                i += 1
                name = sub[:-4] if sub.lower().endswith(".exe") else sub
                try:
                    key = winreg.OpenKey(base, sub)
                    val, _ = winreg.QueryValueEx(key, None)
                    winreg.CloseKey(key)
                except OSError:
                    continue
                if val:
                    entries.append(AppEntry(name, "exe", val, "app_paths"))
    return entries


def _from_start_menu():
    entries = []
    roots = []
    appdata = os.environ.get("APPDATA")
    programdata = os.environ.get("ProgramData")
    if appdata:
        roots.append(os.path.join(
            appdata, r"Microsoft\Windows\Start Menu\Programs"))
    if programdata:
        roots.append(os.path.join(
            programdata, r"Microsoft\Windows\Start Menu\Programs"))
    for root in roots:
        if not os.path.isdir(root):
            continue
        for dirpath, _dirs, files in os.walk(root):
            for f in files:
                if f.lower().endswith(".lnk"):
                    entries.append(AppEntry(
                        f[:-4], "shortcut", os.path.join(dirpath, f),
                        "start_menu"))
    return entries


def _from_start_apps():
    entries = []
    script = ("Get-StartApps | ForEach-Object { "
              "\"$($_.Name)`t$($_.AppID)\" }")
    try:
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-Command", script],
            capture_output=True, text=True, timeout=20)
    except Exception:
        return entries
    for line in proc.stdout.splitlines():
        if "\t" not in line:
            continue
        name, appid = line.split("\t", 1)
        name, appid = name.strip(), appid.strip()
        if name and appid:
            entries.append(AppEntry(name, "store", appid, "start_apps"))
    return entries


def _from_path():
    entries = []
    for exe in ("notepad", "calc", "explorer", "mspaint", "write", "wordpad",
                "spotify", "chrome", "firefox", "code", "msedge", "winword",
                "excel", "powerpnt", "teams", "zoom", "vlc"):
        path = shutil.which(exe)
        if path:
            entries.append(AppEntry(exe, "exe", path, "path"))
    return entries


def discover_apps(include_store=True):
    """Scan installed apps. Returns de-duplicated entries (exe > shortcut > store).

    include_store=False skips the slow PowerShell Get-StartApps scan -
    used for the fast first lookup; a miss falls back to the full scan.
    """
    found = {}
    order = {"exe": 0, "shortcut": 1, "store": 2}
    sources = _from_registry() + _from_path() + _from_start_menu()
    if include_store:
        sources += _from_start_apps()
    for entry in sources:
        k = entry.key
        if not k:
            continue
        prev = found.get(k)
        if prev is None or order[entry.kind] < order[prev.kind]:
            found[k] = entry
    return sorted(found.values(), key=lambda e: e.name.lower())


def save_catalog(entries, path):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump([asdict(e) for e in entries], f, indent=1)
    os.replace(tmp, path)


def load_catalog(path):
    with open(path, encoding="utf-8") as f:
        return [AppEntry(**d) for d in json.load(f)]


# --------------------------------------------------------------------------
# fuzzy matching of what the user said -> catalog entry
# --------------------------------------------------------------------------

def _score(query_key, entry, query_words=()):
    name_key = entry.key
    if not name_key:
        return 0.0
    if query_key == name_key:
        return 1.0
    # initials shorthand: "vs code" -> Visual Studio Code, "ms word" -> Microsoft Word
    name_words = re.findall(r"[a-z0-9]+", entry.name.lower())
    if name_words and query_words:
        # "vs code" / "vscode" -> Visual Studio Code (initials + rest)
        for k in range(1, len(name_words)):
            head = "".join(w[0] for w in name_words[:k])
            if [head] + name_words[k:] == query_words:
                return 0.92
            if len(query_key) >= 4 and \
                    head + "".join(name_words[k:]) == query_key:
                return 0.9
        if len(query_words) >= 2 and all(w in name_words for w in query_words):
            return 0.9
    if name_key.startswith(query_key) or query_key.startswith(name_key):
        return 0.85
    if query_key in name_key or name_key in query_key:
        return 0.7
    # token overlap on the spaced display name
    q_toks = set(re.findall(r"[a-z0-9]+", query_key))
    n_toks = set(re.findall(r"[a-z0-9]+", entry.name.lower()))
    if q_toks and n_toks:
        inter = len(q_toks & n_toks)
        if inter:
            return 0.5 + 0.4 * inter / max(len(q_toks), len(n_toks))
    # small edit distance (typos / slang)
    try:
        from difflib import SequenceMatcher
        r = SequenceMatcher(None, query_key, name_key).ratio()
        return r if r >= 0.75 else 0.0
    except Exception:
        return 0.0


def match_app(query, catalog):
    """(entry, confidence, candidates). entry None if nothing confident."""
    qk = _norm_name(query)
    if not qk or not catalog:
        return None, 0.0, []
    q_words = re.findall(r"[a-z0-9]+", query.lower())
    scored = sorted(((_score(qk, e, q_words), e) for e in catalog),
                    key=lambda se: -se[0])
    candidates = [(s, e) for s, e in scored if s > 0]
    if not candidates:
        return None, 0.0, []
    best_score, best = candidates[0]
    # ambiguity: two different apps both strong and close.
    # An exact (1.0) match is never ambiguous.
    if best_score < 1.0 and len(candidates) > 1 and \
            candidates[1][0] >= 0.85 and \
            best_score - candidates[1][0] < 0.1 and \
            candidates[1][1].key != best.key:
        return None, best_score, candidates[:4]
    if best_score < 0.6:
        return None, best_score, candidates[:4]
    return best, best_score, candidates[:4]


# --------------------------------------------------------------------------
# launching / closing
# --------------------------------------------------------------------------

def launch(entry):
    """Returns dict with status and pid when known."""
    if entry.kind == "exe":
        proc = subprocess.Popen([entry.target])
        return {"status": "launched", "pid": proc.pid, "entry": entry.name}
    if entry.kind == "shortcut":
        os.startfile(entry.target)  # noqa: S606 - user-approved local shortcut
        return {"status": "launched", "pid": None, "entry": entry.name}
    if entry.kind == "store":
        os.startfile(f"shell:AppsFolder\\{entry.target}")
        return {"status": "launched", "pid": None, "entry": entry.name}
    return {"status": "unknown_kind", "pid": None, "entry": entry.name}


def _user32():
    u = ctypes.windll.user32
    u.GetWindowThreadProcessId.argtypes = [ctypes.c_void_p,
                                           ctypes.POINTER(ctypes.c_ulong)]
    return u


def close_window_for_pid(pid):
    u = _user32()
    found = []

    def cb(hwnd, _l):
        p = ctypes.c_ulong(0)
        u.GetWindowThreadProcessId(hwnd, ctypes.byref(p))
        if p.value == pid and u.IsWindowVisible(hwnd):
            found.append(hwnd)
        return True

    CB = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
    u.EnumWindows(CB(cb), 0)
    for hwnd in found:
        u.SendMessageW(hwnd, WM_CLOSE, 0, 0)
    time.sleep(0.6)
    return bool(found)


def close_window_by_title(fragment):
    """WM_CLOSE the first visible top-level window whose title matches."""
    u = _user32()
    needle = fragment.lower()
    found = []

    def cb(hwnd, _l):
        if not u.IsWindowVisible(hwnd):
            return True
        buf = ctypes.create_unicode_buffer(512)
        u.GetWindowTextW(hwnd, buf, 512)
        title = buf.value.strip()
        if title and needle in title.lower():
            found.append((hwnd, title))
        return True

    CB = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
    u.EnumWindows(CB(cb), 0)
    if not found:
        return None
    hwnd, title = found[0]
    u.SendMessageW(hwnd, WM_CLOSE, 0, 0)
    time.sleep(0.6)
    return title
