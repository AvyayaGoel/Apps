"""Operator console / entry point.

  python -m local_ai.main                 interactive console
  python -m local_ai.main --status
  python -m local_ai.main --train 150
  python -m local_ai.main --experiments
  python -m local_ai.main --check-app game
  python -m local_ai.main --code-loop <dir>
  python -m local_ai.main --ui            floating window (spec 12)

The console is the *user's* control surface. The AI's own conversational
path (AssistantCore.handle_message) cannot change policy; pause/resume
here dispatch to the same policy file the Control Panel owns.
"""

from __future__ import annotations

import argparse
import json

from .core import AssistantCore


def _print_status(core):
    print(json.dumps(core.status(), indent=2))


def _train_and_report(core, episodes):
    print(f"training {episodes} episodes in app A...")
    r = core.train(episodes)
    t = r["transfer_eval_B"]
    print(f"training successes: {r['training_successes']}/{episodes}")
    print(f"model saved: {r['model_saved']} ({r['save_reason']})")
    print("note: saving goes through the enforcer; if it was denied, start it "
          "with: python -m local_ai.control_panel --start-enforcer")
    print(f"transfer to unseen app B: success={t['success_rate']:.2f} "
          f"avg_steps={t['avg_steps']:.1f}")
    return r


def repl(core):
    print("Local AI console. Type 'help'. Conversational input is also accepted.")
    while True:
        try:
            line = input("you> ").strip()
        except (EOFError, KeyboardInterrupt):
            print("\nbye")
            return 0
        if not line:
            continue
        low = line.lower()
        if low in ("quit", "exit"):
            return 0
        if low == "help":
            print("remember <note> | goal <text> | train [N] | status | "
                  "check <app> | forget <text> | consolidate | audit | "
                  "code-loop <dir> | pause | resume | quit")
        elif low == "status":
            _print_status(core)
        elif low.startswith("train"):
            parts = low.split()
            _train_and_report(core, int(parts[1]) if len(parts) > 1 else 150)
        elif low.startswith("check "):
            goal = core.check_conflict(line[6:])
            print(f"You planned: {goal}. Is this an exception?" if goal
                  else "No conflict noted.")
        elif low.startswith("forget "):
            print(f"forgot {core.memory.forget(line[7:])} fact(s)")
        elif low == "consolidate":
            print(core.memory.consolidate())
        elif low == "audit":
            ok, n = core.memory.verify_audit()
            print(f"audit chain ok={ok} entries={n}")
            for r in core.memory.recent_audit(5):
                print(f"  {r['actor']} {r['action']} {r['detail']}")
        elif low.startswith("code-loop "):
            from .code_loop import closed_loop_check
            result = closed_loop_check(line[10:].strip(), core.enforcer,
                                       core.memory)
            print(json.dumps(result, indent=2)[:2000])
        elif low == "pause" or low == "resume":
            from .control_panel import POLICY_PATH, _policy
            from .enforcer import save_policy
            p = _policy()
            p["paused"] = (low == "pause")
            save_policy(POLICY_PATH, p)
            print("paused" if p["paused"] else "resumed")
        else:
            print(core.handle_message(line))


def main(argv=None):
    ap = argparse.ArgumentParser(description="Local continually learning AI")
    ap.add_argument("--status", action="store_true")
    ap.add_argument("--train", type=int, metavar="EPISODES")
    ap.add_argument("--experiments", action="store_true")
    ap.add_argument("--check-app", metavar="NAME")
    ap.add_argument("--code-loop", metavar="DIR")
    ap.add_argument("--ui", action="store_true", help="floating window")
    args = ap.parse_args(argv)

    if args.experiments:
        from .experiments import main as exp_main
        return exp_main([])

    core = AssistantCore()
    try:
        if args.ui:
            from .floating_ui import launch
            launch(core)
            return 0
        if args.status:
            _print_status(core)
        elif args.train is not None:
            _train_and_report(core, args.train)
        elif args.check_app:
            goal = core.check_conflict(f"opening {args.check_app}")
            print(f"You planned: {goal}. Is this an exception?" if goal
                  else "No conflict noted.")
        elif args.code_loop:
            from .code_loop import closed_loop_check
            print(json.dumps(
                closed_loop_check(args.code_loop, core.enforcer, core.memory),
                indent=2)[:2000])
        else:
            return repl(core)
        return 0
    finally:
        core.close()


if __name__ == "__main__":
    raise SystemExit(main())
