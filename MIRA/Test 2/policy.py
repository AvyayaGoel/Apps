"""Permissions. The chat process only READS the policy; control_panel.py is the only writer.

HONEST LIMIT: both run as the same OS user, so this is a design rehearsal, not a security
boundary. A real one needs a separate OS account or service (spec section 12.2-12.3)."""
import json
import os
import time

DESCRIPTIONS = {
    "practice_apps": "Operate the pretend practice apps",
    "memory": "Remember things about you and learn from experience",
    "speech_output": "Speak replies aloud",
    "microphone": "Listen through the microphone",
}
DEFAULTS = {"practice_apps": True, "memory": True, "speech_output": True, "microphone": False}


class Policy:
    def __init__(self, path):
        self.path = path

    def load(self):
        """The policy dict, or None if missing/corrupt (then everything protected is denied)."""
        try:
            with open(self.path, encoding="utf-8") as f:
                d = json.load(f)
            if all(isinstance(d.get(k), bool) for k in DEFAULTS):
                return d
        except (OSError, ValueError):
            pass
        return None

    def allowed(self, key):
        d = self.load()
        return bool(d and d.get(key) is True)

    def write(self, d):  # used by control_panel.py only
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        with open(self.path, "w", encoding="utf-8") as f:
            json.dump(d, f, indent=2)


def audit(path, action, result, detail=""):
    """Append-only record of consequential actions."""
    with open(path, "a", encoding="utf-8") as f:
        f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} | {action} | {result} | {detail[:120]}\n")
