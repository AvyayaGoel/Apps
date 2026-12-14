"""Mira console (spec 12/14A): event-driven REPL, no polling.

Commands:
  train [episodes]          learn on simulated app A, evaluate transfer to B
  probe                     behaviourally probe unfamiliar app B
  status                    learner/memory/RAM/policy status
  remember <note> | goal <text>
  filetask                  real-filesystem sandbox demo (train A -> verify B)
  notepad-write <path> <text...>   real Notepad via computer_operate gate
  code-fix <dir> [--apply]  closed-loop fix with learned repair patterns
  teach-fix <find>::<replace>  teach a repair for the most recent failure
                               signature of the last code-fix run
  consolidate               run memory consolidation, show report
  audit                     last audit entries + chain verification
  features                  which clues Mira has learned to trust
  pause-info                why pausing lives in the Control Panel
  quit
Unknown text is treated as conversation (goals/conflicts/memory reply).
"""

from __future__ import annotations

import argparse
import os
import sys

from .core import DATA_DIR, PROJECT_ROOT, Mira
from .enforcer import ensure_policy
from .voice import Speaker, available, list_voices, shorten_for_speech, speak


def _print_kv(d, indent="  "):
    for k, v in d.items():
        print(f"{indent}{k}: {v}")


def repl(mira, voice_on=False):
    print("Mira (Test 5). Type a command or just talk. 'quit' to exit. "
          "Try: hello | what can you do | what am i doing | open spotify | voice on")
    speaker = Speaker()
    if voice_on:
        if available():
            speaker.start()
            print("(voice on - Mira will speak her replies)")
        else:
            print("(voice requested but no Windows voice found - text only)")
    last_signature = None
    while True:
        try:
            line = input("mira> ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            break
        if not line:
            continue
        low = line.lower()
        if low in ("quit", "exit"):
            break
        elif low.startswith("voice"):
            arg = low.split()[1] if len(low.split()) > 1 else ""
            if arg == "on":
                if available():
                    speaker.start()
                    print("Voice on.")
                    speaker.say("Hello, I'm Mira. Voice on.")
                else:
                    print("No Windows voice found on this machine.")
            elif arg == "off":
                speaker.enabled = False
                print("Voice off.")
            elif arg == "test":
                print("Voices installed:", ", ".join(list_voices()) or "none")
                speak("Hello, I am Mira. This is my speaking voice.")
                print("(spoke a test line - did you hear it?)")
            elif arg == "list":
                print("\n".join(list_voices()) or "none found")
            else:
                print("usage: voice on | voice off | voice test | voice list")
        elif low.startswith("train"):
            n = int(low.split()[1]) if len(low.split()) > 1 else 120
            res = mira.train_sim("A", episodes=n)
            print(f"trained {res['episodes']} episodes, "
                  f"training successes {res['training_successes']}, "
                  f"model saved: {res['model_saved']} ({res['save_reason']})")
            print(f"transfer to B (frozen): {res['transfer_eval_B']}")
            print(f"trusted clues: {res['selected_features']}")
            if speaker.enabled:
                speaker.say(f"Training done. On the unseen app, I now "
                            f"succeed {res['transfer_eval_B']['success_rate']:.0%}.")
        elif low == "probe":
            report = mira.probe_app("B")
            for act, r in report.items():
                print(f"  {act:<22} abstract={r['abstract']:<22} "
                      f"label={r['label']!r:<16} delta={r['delta']} error={r['error']}")
            print("Probe transitions recorded; train to consolidate them into skill.")
        elif low == "status":
            _print_kv(mira.status())
        elif low == "features":
            print("per-clue predictive gain (nats, given the action):")
            for k, v in sorted(mira.learner.feature_report().items(),
                               key=lambda kv: -kv[1]):
                print(f"  {k:<16} {v:.3f}")
            print(f"trusted (selected): {mira.learner.select_features()}")
        elif low == "filetask":
            sandbox = os.path.join(mira.data_dir, "sandbox")
            res = mira.file_task_demo(sandbox)
            print(f"episode: {res['episode']}")
            print(f"verified from disk: {res['verified']}")
        elif low.startswith("notepad-write "):
            rest = line[len("notepad-write "):].strip()
            path, _, text = rest.partition(" ")
            if not text:
                print("usage: notepad-write <path> <text...>")
                continue
            res = mira.notepad_write(path, text)
            print(res)
        elif low.startswith("code-fix "):
            rest = line[len("code-fix "):].strip()
            apply = rest.endswith("--apply")
            if apply:
                rest = rest[: -len("--apply")].strip()
            res = mira.code_fix(rest, apply=apply)
            last_signature = res.get("signature") or last_signature
            for k in ("status", "signature", "before_passed", "after_passed",
                      "patched_file", "reason", "allowed"):
                if k in res:
                    print(f"  {k}: {res[k]}")
            if res.get("status") == "no_learned_repair_for_signature":
                print("  (teach one with: teach-fix <find>::<replace>)")
        elif low.startswith("teach-fix "):
            if not last_signature:
                print("no recent failure signature - run code-fix on a failing project first")
                continue
            body = line[len("teach-fix "):]
            find, sep, repl_text = body.partition("::")
            print(mira.teach_repair(last_signature, find.strip(), repl_text.strip()))
        elif low == "consolidate":
            print(mira.memory.consolidate())
            ok, msg = mira.memory.verify_audit()
            print(f"audit chain: {'OK' if ok else 'BROKEN'} ({msg})")
        elif low == "audit":
            for r in mira.memory.audit_tail(10):
                print(f"#{r['seq']} {r['actor']:<9} {r['event']:<26} {r['detail'][:70]}")
        elif low == "pause-info":
            print("Pausing is the Control Panel's job, not Mira's (spec 12.2).")
            print("Run: python -m mira.control_panel pause")
        else:
            reply = mira.handle_message(line)
            print(reply)
            if speaker.enabled:
                speaker.say(shorten_for_speech(reply))
    speaker.shutdown()
    mira.close()


def main(argv=None):
    ap = argparse.ArgumentParser(description="Mira - Test 4 console")
    ap.add_argument("--data-dir", default=DATA_DIR)
    ap.add_argument("--ui", action="store_true", help="floating window instead of REPL")
    ap.add_argument("--voice", action="store_true", help="speak replies aloud")
    args = ap.parse_args(argv)
    ensure_policy(os.path.join(args.data_dir, "policy.json"),
                  [PROJECT_ROOT, os.path.join(PROJECT_ROOT, "data")])
    mira = Mira(data_dir=args.data_dir)
    try:
        if args.ui:
            from .floating_ui import run
            run(mira, voice_on=args.voice)
        else:
            repl(mira, voice_on=args.voice)
    finally:
        try:
            mira.close()
        except Exception:
            pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
