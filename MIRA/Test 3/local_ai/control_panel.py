"""User Control Panel (spec 12.1) - separate from the AI, outside its authority.

This is the ONLY component (besides one-time setup) that writes policy.json.
The AI can request actions through the enforcer; it cannot edit policy,
move the pause switch, or read/write this panel. Launch the GUI with:

    python -m local_ai.control_panel --gui

Headless use (also used by tests):
    python -m local_ai.control_panel --status
    python -m local_ai.control_panel --pause | --resume
    python -m local_ai.control_panel --allow file_delete
    python -m local_ai.control_panel --deny network
    python -m local_ai.control_panel --start-enforcer
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys

from .enforcer import (CATEGORIES, DEFAULT_PORT, ensure_policy, load_policy,
                       save_policy)

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_DIR = os.path.join(PROJECT_ROOT, "data")
POLICY_PATH = os.path.join(DATA_DIR, "policy.json")
AUDIT_PATH = os.path.join(DATA_DIR, "enforcer_audit.jsonl")


def _policy():
    return ensure_policy(POLICY_PATH, DATA_DIR)


def _set_category(policy, category, allowed):
    policy["allow"][category] = allowed
    req = policy.setdefault("require_approval", [])
    if allowed and category in req:
        req.remove(category)  # user approved this category in the panel
    if not allowed and category not in req and category in (
            "file_delete", "process_execute", "network"):
        req.append(category)


def start_enforcer():
    proc = subprocess.Popen(
        [sys.executable, "-m", "local_ai.enforcer_server",
         "--policy", POLICY_PATH, "--port", str(DEFAULT_PORT)],
        cwd=PROJECT_ROOT,
        creationflags=getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
                      | getattr(subprocess, "DETACHED_PROCESS", 0),
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return proc.pid


def audit_tail(n=10):
    lines = []
    if os.path.exists(AUDIT_PATH):
        with open(AUDIT_PATH, encoding="utf-8") as f:
            lines = f.readlines()[-n:]
    return [json.loads(x) for x in lines if x.strip()]


def cli_status():
    p = _policy()
    print(json.dumps(p, indent=2))
    print("--- recent enforcer decisions ---")
    for rec in audit_tail(10):
        r = rec.get("request", {})
        print(f"allow={rec.get('allow')} {r.get('category', '?')} "
              f"{r.get('path', '')} -> {rec.get('reason')}")


def launched_gui():
    import tkinter as tk
    from tkinter import messagebox

    policy = _policy()
    root = tk.Tk()
    root.title("Local AI - Control Panel (outside the AI's authority)")
    root.geometry("520x460")
    status = tk.Label(root, text="", anchor="w")
    vars_ = {}
    paused_var = tk.BooleanVar(value=policy.get("paused", False))

    tk.Label(root, text="Permissions (AI may request; enforcer decides)",
             font=("Segoe UI", 10, "bold")).pack(anchor="w", padx=10, pady=6)
    for cat in CATEGORIES:
        v = tk.BooleanVar(value=bool(policy.get("allow", {}).get(cat)))
        vars_[cat] = v
        tk.Checkbutton(root, text=cat, variable=v).pack(anchor="w", padx=20)
    tk.Checkbutton(root, text="PAUSED - deny everything", variable=paused_var,
                   fg="darkred").pack(anchor="w", padx=20, pady=4)
    tk.Label(root, text="Allowed roots (one per line):").pack(anchor="w", padx=10)
    roots_box = tk.Text(root, height=3)
    roots_box.insert("1.0", "\n".join(policy.get("allowed_roots", [])))
    roots_box.pack(fill="x", padx=10)

    def refresh():
        cur = _policy()
        paused_var.set(cur.get("paused", False))
        for cat, v in vars_.items():
            v.set(bool(cur.get("allow", {}).get(cat)))
        status.config(text=f"policy: {POLICY_PATH}\npaused={cur.get('paused')}")

    def save():
        p = _policy()
        for cat, v in vars_.items():
            _set_category(p, cat, v.get())
        p["paused"] = paused_var.get()
        p["allowed_roots"] = [x.strip() for x in roots_box.get("1.0", "end")
        .splitlines() if x.strip()]
        save_policy(POLICY_PATH, p)
        refresh()
        messagebox.showinfo("Control Panel", "Policy saved. "
                                             "The enforcer applies it immediately.")

    def toggle_pause():
        p = _policy()
        p["paused"] = not p.get("paused", False)
        save_policy(POLICY_PATH, p)
        refresh()

    btns = tk.Frame(root)
    tk.Button(btns, text="Save policy", command=save).pack(side="left", padx=4)
    tk.Button(btns, text="Pause / resume AI", command=toggle_pause).pack(side="left", padx=4)
    tk.Button(btns, text="Start enforcer", command=start_enforcer).pack(side="left", padx=4)
    tk.Button(btns, text="Reload view", command=refresh).pack(side="left", padx=4)
    btns.pack(anchor="w", padx=10, pady=8)
    status.pack(anchor="w", padx=10)
    refresh()
    root.mainloop()


def main(argv=None):
    ap = argparse.ArgumentParser(description="AI Control Panel")
    ap.add_argument("--gui", action="store_true")
    ap.add_argument("--status", action="store_true")
    ap.add_argument("--pause", action="store_true")
    ap.add_argument("--resume", action="store_true")
    ap.add_argument("--allow", metavar="CATEGORY")
    ap.add_argument("--deny", metavar="CATEGORY")
    ap.add_argument("--add-root", metavar="PATH")
    ap.add_argument("--start-enforcer", action="store_true")
    args = ap.parse_args(argv)

    if args.gui:
        launched_gui()
        return 0
    if args.start_enforcer:
        print(f"enforcer started, pid={start_enforcer()}")
        return 0
    policy = _policy()
    changed = False
    if args.pause:
        policy["paused"] = True
        changed = True
    if args.resume:
        policy["paused"] = False
        changed = True
    for cat, allowed in ((args.allow, True), (args.deny, False)):
        if cat:
            if cat not in CATEGORIES:
                print(f"unknown category {cat}; valid: {CATEGORIES}")
                return 2
            _set_category(policy, cat, allowed)
            changed = True
    if args.add_root:
        roots = policy.setdefault("allowed_roots", [])
        if os.path.abspath(args.add_root) not in roots:
            roots.append(os.path.abspath(args.add_root))
        changed = True
    if changed:
        save_policy(POLICY_PATH, policy)
        print("policy updated")
    cli_status()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
