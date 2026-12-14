"""Control Panel (spec 12.1) - the ONLY writer of policy.json.

CLI:  python -m mira.control_panel show
      python -m mira.control_panel allow <category>
      python -m mira.control_panel deny <category>
      python -m mira.control_panel approve <category>   (remove from require_approval)
      python -m mira.control_panel unapprove <category>
      python -m mira.control_panel pause | resume
      python -m mira.control_panel addsandbox <path>
      python -m mira.control_panel audit [n] | verify-audit
      python -m mira.control_panel --gui                (Tk window)

Mira (the AI) cannot call any of this: conversational policy-change
requests are denied by the enforcer (spec 12.2). The panel is a separate
program the user runs; in this prototype it happens to share an OS user -
making that an OS boundary needs separate accounts (README).
"""

from __future__ import annotations

import argparse
import os
import sys

from .core import DATA_DIR, PROJECT_ROOT
from .enforcer import CATEGORIES, ensure_policy, load_policy, save_policy
from .memory import Memory


def _paths(data_dir):
    return (os.path.join(data_dir, "policy.json"),
            os.path.join(data_dir, "memory.db"))


def show(data_dir):
    policy_path, _ = _paths(data_dir)
    roots = [PROJECT_ROOT, os.path.join(PROJECT_ROOT, "data")]
    p = ensure_policy(policy_path, roots)
    lines = [f"paused: {p['paused']}", "allowed_roots:"]
    lines += [f"  {r}" for r in p["allowed_roots"]]
    lines.append("categories (allow / needs-approval):")
    for c in CATEGORIES:
        lines.append(f"  {c:<20} allow={p['allow'].get(c, False)} "
                     f"approval={c in p['require_approval']}")
    return "\n".join(lines)


def edit_policy(data_dir, fn):
    policy_path, _ = _paths(data_dir)
    roots = [PROJECT_ROOT, os.path.join(PROJECT_ROOT, "data")]
    p = ensure_policy(policy_path, roots)
    fn(p)
    save_policy(policy_path, p)
    return p


def run_gui(data_dir):
    import tkinter as tk
    from tkinter import messagebox

    policy_path, _ = _paths(data_dir)
    roots = [PROJECT_ROOT, os.path.join(PROJECT_ROOT, "data")]
    policy = ensure_policy(policy_path, roots)

    root = tk.Tk()
    root.title("Mira Control Panel (user only - Mira cannot use this)")
    root.geometry("460x480")
    vars_ = {}
    tk.Label(root, text=f"Policy: {policy_path}", anchor="w").pack(fill="x")
    tk.Label(root, text="Mira may request; this panel (and the enforcer) decide.",
             anchor="w").pack(fill="x")
    paused_var = tk.BooleanVar(value=policy["paused"])
    tk.Checkbutton(root, text="Pause Mira (deny everything)",
                   variable=paused_var).pack(anchor="w")
    for cat in CATEGORIES:
        frame = tk.Frame(root)
        allow_v = tk.BooleanVar(value=policy["allow"].get(cat, False))
        appr_v = tk.BooleanVar(value=cat in policy["require_approval"])
        vars_[cat] = (allow_v, appr_v)
        tk.Checkbutton(frame, text=f"{cat:<20} allow", variable=allow_v).pack(side="left")
        tk.Checkbutton(frame, text="needs approval", variable=appr_v).pack(side="left")
        frame.pack(anchor="w")
    sb = tk.Text(root, height=6)
    sb.pack(fill="both", expand=True)

    def save():
        def upd(p):
            p["paused"] = paused_var.get()
            for cat, (av, pv) in vars_.items():
                p["allow"][cat] = av.get()
            p["require_approval"] = [c for c, (_a, pv) in vars_.items() if pv.get()]

        edit_policy(data_dir, upd)
        sb.insert("end", "saved. (Enforcer reads the new policy on next request.)\n")

    tk.Button(root, text="Save policy", command=save).pack(pady=6)
    root.mainloop()


def main(argv=None):
    ap = argparse.ArgumentParser(description="Mira Control Panel (user only)")
    ap.add_argument("--data-dir", default=DATA_DIR)
    ap.add_argument("--gui", action="store_true")
    ap.add_argument("command", nargs="?", default="show")
    ap.add_argument("arg", nargs="?")
    args = ap.parse_args(argv)
    if args.gui:
        run_gui(args.data_dir)
        return 0
    cmd = args.command
    if cmd == "show":
        print(show(args.data_dir))
    elif cmd in ("allow", "deny"):
        cat = args.arg
        if cat not in CATEGORIES:
            print(f"unknown category {cat!r}; choices: {', '.join(CATEGORIES)}")
            return 2
        edit_policy(args.data_dir,
                    lambda p: p["allow"].__setitem__(cat, cmd == "allow"))
        print(f"{cat}: allowed={cmd == 'allow'}")
    elif cmd in ("approve", "unapprove"):
        cat = args.arg

        def upd(p, cat=cat, cmd=cmd):
            lst = p["require_approval"]
            if cmd == "approve" and cat in lst:
                lst.remove(cat)
            if cmd == "unapprove" and cat not in lst:
                lst.append(cat)

        edit_policy(args.data_dir, upd)
        print(f"{cat}: require_approval updated")
    elif cmd in ("pause", "resume"):
        edit_policy(args.data_dir,
                    lambda p: p.__setitem__("paused", cmd == "pause"))
        print(f"paused = {cmd == 'pause'}")
    elif cmd == "addsandbox":
        path = os.path.abspath(args.arg)

        def upd(p, path=path):
            if path not in p["allowed_roots"]:
                p["allowed_roots"].append(path)

        edit_policy(args.data_dir, upd)
        print(f"added sandbox root: {path}")
    elif cmd == "audit":
        n = int(args.arg or 20)
        mem = Memory(_paths(args.data_dir)[1])
        for r in mem.audit_tail(n):
            print(f"#{r['seq']} {r['actor']:<9} {r['event']:<28} {r['detail'][:80]}")
        mem.close()
    elif cmd == "verify-audit":
        mem = Memory(_paths(args.data_dir)[1])
        ok, msg = mem.verify_audit()
        print(f"audit chain: {'OK' if ok else 'BROKEN'} ({msg})")
        mem.close()
    else:
        print(f"unknown command {cmd!r}")
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
