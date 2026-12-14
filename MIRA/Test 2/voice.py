"""Speech. Output uses the voice already built into your operating system (nothing to install).
Input is optional and off by default: it needs the microphone permission in the Control Panel."""
import glob
import json
import os
import shutil
import subprocess
import sys

WIN_CMD = ["powershell", "-NoProfile", "-NonInteractive", "-Command",
           "[Console]::InputEncoding=[Text.Encoding]::UTF8; Add-Type -AssemblyName System.Speech; "
           "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
           "$s.Speak([Console]::In.ReadToEnd())"]


class Voice:
    def __init__(self):
        self.proc = None
        if sys.platform == "win32":
            self.cmd, self.label = WIN_CMD, "Windows built-in voice"
        elif sys.platform == "darwin" and shutil.which("say"):
            self.cmd, self.label = ["say"], "macOS built-in voice"
        else:
            exe = next((c for c in ("espeak-ng", "espeak") if shutil.which(c)), None)
            self.cmd = [exe, "--stdin"] if exe else None
            self.label = exe or "none found (install espeak-ng for speech on Linux)"

    @property
    def available(self):
        return self.cmd is not None

    def say(self, text):
        if not self.cmd or not text:
            return
        self.stop()
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        try:
            self.proc = subprocess.Popen(self.cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                                         stderr=subprocess.DEVNULL, creationflags=flags)
            self.proc.stdin.write(text.encode("utf-8"))
            self.proc.stdin.close()
        except OSError:
            self.cmd = None

    def wait(self):
        if self.proc:
            self.proc.wait()

    def stop(self):
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()


class Listener:
    """Offline listening with Vosk. This is a small pretrained speech-recognition model, so it is
    optional: you decide whether that counts as 'external AI' for you. Typing always works."""

    def __init__(self, base):
        self.model_dir = next(iter(sorted(glob.glob(os.path.join(base, "models", "*")))), None)
        self.rec = None

    def check(self):
        """None if ready, otherwise a plain-words reason why not."""
        try:
            import sounddevice  # noqa: F401
            import vosk  # noqa: F401
        except ImportError:
            return "Listening needs: pip install vosk sounddevice"
        if not self.model_dir:
            return "Put a Vosk model folder inside the 'models' folder (see README)."
        return None

    def listen(self):
        import queue
        import sounddevice as sd
        import vosk
        if self.rec is None:  # loaded only when first used (costs RAM)
            vosk.SetLogLevel(-1)
            self.rec = vosk.KaldiRecognizer(vosk.Model(self.model_dir), 16000)
        q = queue.Queue()
        with sd.RawInputStream(samplerate=16000, blocksize=8000, dtype="int16", channels=1,
                               callback=lambda data, frames, t, status: q.put(bytes(data))):
            while True:
                if self.rec.AcceptWaveform(q.get()):
                    text = json.loads(self.rec.Result()).get("text", "")
                    if text:
                        return text
