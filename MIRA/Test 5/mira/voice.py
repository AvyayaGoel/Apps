"""Spoken replies (spec section 11) - local, offline, no cloud voice.

Uses the best *installed* Windows speech voice via PowerShell's
System.Speech (SAPI). On this machine that is Microsoft Zira / David
Desktop - intelligible and instant, but classic synthesis, not a modern
neural voice. There is no local neural TTS in the stdlib, and shipping
one would mean a large model download, against the local/100 MB design;
if a neural voice is ever added it plugs in behind this same interface
(``speak``), as an on-demand specialist (spec 14I, loaded only when
voice is on).

Selection: ``$MIRA_VOICE_NAME`` wins; otherwise the first installed voice
from a preference list (natural-sounding names first), else the system
default. Fail-soft everywhere: no PowerShell/voice -> speak() returns
False and Mira simply stays text-only. ``$MIRA_DISABLE_VOICE=1`` silences
it (used by tests). Microphone *input* is not implemented here - that
needs a recognition engine (Test 2 documented the optional Vosk path);
voice output only, and it never authorises anything by itself.
"""

from __future__ import annotations

import os
import queue
import subprocess
import threading

_PREFERRED = ["Microsoft Zira Desktop", "Microsoft Aria", "Microsoft Jenny",
              "Microsoft Hazel Desktop", "Microsoft David Desktop",
              "Microsoft Guy", "Microsoft Mark"]

_PS_SPEAK = r"""
Add-Type -AssemblyName System.Speech
$s = New-Object System.Speech.Synthesis.SpeechSynthesizer
try {
  $name = $env:MIRA_VOICE_NAME
  if (-not $name) { $name = '__PREFERRED__' }
  $voices = $s.GetInstalledVoices()
  $match = $voices | Where-Object { $_.VoiceInfo.Name -eq $name } | Select-Object -First 1
  if (-not $match) {
    foreach ($p in '__PREFERRED_LIST__'.Split(';')) {
      $match = $voices | Where-Object { $_.VoiceInfo.Name -eq $p } | Select-Object -First 1
      if ($match) { break }
    }
  }
  if ($match) { $s.SelectVoice($match.VoiceInfo.Name) }
  $s.Rate = -1
  $s.Volume = 100
  $text = [Console]::In.ReadToEnd()
  if ($text.Trim()) { $s.Speak($text) }
} finally { $s.Dispose() }
"""

_PS_LIST = r"""
Add-Type -AssemblyName System.Speech
$s = New-Object System.Speech.Synthesis.SpeechSynthesizer
$s.GetInstalledVoices() | ForEach-Object { $_.VoiceInfo.Name }
$s.Dispose()
"""


def disabled():
    return os.environ.get("MIRA_DISABLE_VOICE") == "1"


def shorten_for_speech(text, max_chars=220):
    """One or two short sentences - speech should stay brief (spec 7.1)."""
    text = " ".join(str(text).split())
    if len(text) <= max_chars:
        return text
    cut = text[:max_chars]
    for sep in (". ", "! ", "? "):
        idx = cut.rfind(sep)
        if idx > 60:
            return cut[: idx + 1]
    return cut.rsplit(" ", 1)[0] + "."


def available():
    if disabled():
        return False
    try:
        return list_voices() != []
    except Exception:
        return False


def list_voices():
    proc = subprocess.run(
        ["powershell", "-NoProfile", "-Command", _PS_LIST],
        capture_output=True, text=True, timeout=30)
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr.strip()[:200])
    return [ln.strip() for ln in proc.stdout.splitlines() if ln.strip()]


def speak(text, timeout=60):
    """Block until spoken. Returns True if the voice actually spoke."""
    if disabled():
        return False
    text = shorten_for_speech(text)
    if not text:
        return False
    script = (_PS_SPEAK
              .replace("__PREFERRED_LIST__", ";".join(_PREFERRED))
              .replace("__PREFERRED__", _PREFERRED[0]))
    try:
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-Command", script],
            input=text, capture_output=True, text=True, timeout=timeout)
        return proc.returncode == 0
    except Exception:
        return False


class Speaker:
    """One background worker so the console never blocks on speech and
    replies are spoken in order, never overlapping."""

    def __init__(self):
        self._q = queue.Queue()
        self._thread = None
        self.enabled = False

    def start(self):
        if self._thread is None:
            self._thread = threading.Thread(target=self._run, daemon=True)
            self._thread.start()
        self.enabled = True

    def say(self, text):
        if self.enabled:
            self._q.put(text)

    def _run(self):
        while True:
            text = self._q.get()
            if text is None:
                return
            speak(text)

    def shutdown(self):
        self.enabled = False
        if self._thread is not None:
            self._q.put(None)
            self._thread.join(timeout=2)
            self._thread = None
