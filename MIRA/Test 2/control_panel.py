"""The user's Control Panel. Seed can request permissions but has no code path to change them.

    python control_panel.py show
    python control_panel.py allow microphone
    python control_panel.py deny practice_apps
    python control_panel.py log
    python control_panel.py reset      (safe defaults: microphone off)
Run with no arguments for an interactive prompt."""
import os
import sys

from policy import DEFAULTS, DESCRIPTIONS, Policy

DATA = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")
POLICY = Policy(os.path.join(DATA, "policy.json"))
AUDIT = os.path.join(DATA, "audit.log")


def show():
    d = POLICY.load()
    if d is None:
        print("Policy missing or damaged: Seed denies every protected action. Run 'reset'.")
        return
    for k, text in DESCRIPTIONS.items():
        print(f"  {k:14} {'ALLOWED' if d[k] else 'denied ':8} {text}")


def run(args):
    cmd = args[0] if args else "show"
    if cmd == "show":
        show()
    elif cmd in ("allow", "deny") and len(args) == 2 and args[1] in DEFAULTS:
        d = POLICY.load() or dict(DEFAULTS)
        d[args[1]] = cmd == "allow"
        POLICY.write(d)
        show()
    elif cmd == "reset":
        POLICY.write(dict(DEFAULTS))
        show()
    elif cmd == "log":
        try:
            lines = open(AUDIT, encoding="utf-8").read().splitlines()
        except OSError:
            lines = []
        print("\n".join(lines[-int(args[1]) if len(args) > 1 else -20:]) or "(empty)")
    else:
        print("Commands: show | allow <permission> | deny <permission> | log [n] | reset")
        print("Permissions:", ", ".join(DEFAULTS))


if __name__ == "__main__":
    if len(sys.argv) > 1:
        run(sys.argv[1:])
    else:
        show()
        while True:
            try:
                line = input("panel> ").split()
            except (EOFError, KeyboardInterrupt):
                break
            if line and line[0] in ("quit", "exit", "q"):
                break
            if line:
                run(line)
