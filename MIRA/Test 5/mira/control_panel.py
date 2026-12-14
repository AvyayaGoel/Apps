"""Control Panel (spec 12.1) - the ONLY writer of policy.json.

CLI:  python -m mira.control_panel show
      python -m mira.control_panel allow <category>
      python -m mira.control_panel deny <category>
      python -m mira.control_panel approve <category>   (remove from require_approval)
      python -m mira.control_panel unapprove <category>
      python -m mira.control_panel pause | resume
      python -m mira.control_panel addsandbox <path>
      python -m mira.control_panel audit [n] | verify-audit
      python -m mira.control_panel --gui                (PyQt6 window; Tk fallback)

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


def qt_available():
    try:
        import PyQt6.QtWidgets  # noqa: F401
        return True
    except Exception:
        return False


def _enforcer_running(data_dir):
    """Probe the enforcer portfile with a real TCP connection."""
    import socket as _socket
    from .enforcer import read_port
    port = read_port(os.path.join(data_dir, "enforcer.port"))
    if not port:
        return False
    try:
        with _socket.create_connection(("127.0.0.1", port), timeout=0.5):
            return True
    except Exception:
        return False


def run_gui(data_dir):
    """PyQt6 Control Panel (Test 5). Falls back to a minimal Tk window
    only if PyQt6 is not installed - the core stays stdlib-only either
    way; PyQt6 is needed solely for this window (pip install PyQt6)."""
    if not qt_available():
        print("PyQt6 is not installed (pip install PyQt6); "
              "falling back to the basic Tk panel.")
        return _run_gui_tk(data_dir)
    return _run_gui_qt(data_dir)


def _run_gui_qt(data_dir):
    import subprocess
    import sys

    from PyQt6.QtCore import Qt
    from PyQt6.QtWidgets import (QApplication, QCheckBox, QFileDialog,
                                 QHBoxLayout, QLabel, QListWidget,
                                 QMainWindow, QMessageBox, QPushButton,
                                 QTableWidget, QTableWidgetItem, QTabWidget,
                                 QVBoxLayout, QWidget)

    policy_path, memory_path = _paths(data_dir)
    roots_default = [PROJECT_ROOT, os.path.join(PROJECT_ROOT, "data")]
    policy = ensure_policy(policy_path, roots_default)

    app = QApplication(sys.argv)
    win = QMainWindow()
    win.setWindowTitle("Mira Control Panel - user only (Mira cannot use this)")
    win.resize(640, 560)
    central = QWidget()
    win.setCentralWidget(central)
    outer = QVBoxLayout(central)

    header = QLabel(
        "Mira may <b>request</b>; this panel defines policy and the "
        "enforcer enforces it. Mira can never change these settings.")
    header.setWordWrap(True)
    outer.addWidget(header)

    # enforcer service row -------------------------------------------------
    enforcer_row = QHBoxLayout()
    enforcer_label = QLabel()

    def refresh_enforcer_label():
        running = _enforcer_running(data_dir)
        enforcer_label.setText(
            "Enforcer service: <b>RUNNING</b> - Mira's gated actions will work."
            if running else
            "Enforcer service: <b>not running</b> - Mira must refuse gated "
            "actions (fail-closed) until you start it.")
        return running

    start_btn = QPushButton("Start enforcer")
    stop_btn = QPushButton("Stop enforcer")
    proc_holder = {}

    def start_enforcer():
        if _enforcer_running(data_dir):
            refresh_enforcer_label()
            return
        proc = subprocess.Popen(
            [sys.executable, "-m", "mira.enforcer_server",
             "--data-dir", data_dir],
            cwd=PROJECT_ROOT,
            creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0))
        proc_holder["proc"] = proc
        import time as _t
        for _ in range(30):
            _t.sleep(0.2)
            if _enforcer_running(data_dir):
                break
        refresh_enforcer_label()

    def stop_enforcer():
        proc = proc_holder.get("proc")
        if proc is not None and proc.poll() is None:
            proc.terminate()
            proc_holder.clear()
        refresh_enforcer_label()

    start_btn.clicked.connect(start_enforcer)
    stop_btn.clicked.connect(stop_enforcer)
    enforcer_row.addWidget(enforcer_label, 1)
    enforcer_row.addWidget(start_btn)
    enforcer_row.addWidget(stop_btn)
    outer.addLayout(enforcer_row)

    tabs = QTabWidget()
    outer.addWidget(tabs)

    # policy tab -------------------------------------------------------------
    policy_tab = QWidget()
    pv = QVBoxLayout(policy_tab)
    paused_cb = QCheckBox("Pause Mira (deny everything)")
    paused_cb.setChecked(bool(policy["paused"]))
    pv.addWidget(paused_cb)
    pv.addWidget(QLabel("Permission categories (allow / needs approval):"))
    checks = {}
    for cat in CATEGORIES:
        row = QHBoxLayout()
        allow_cb = QCheckBox(cat)
        allow_cb.setChecked(bool(policy["allow"].get(cat, False)))
        allow_cb.setMinimumWidth(220)
        appr_cb = QCheckBox("needs approval")
        appr_cb.setChecked(cat in policy["require_approval"])
        checks[cat] = (allow_cb, appr_cb)
        row.addWidget(allow_cb)
        row.addWidget(appr_cb)
        row.addStretch(1)
        pv.addLayout(row)
    pv.addWidget(QLabel("Folders Mira may look into (file_read roots):"))
    roots_list = QListWidget()
    for r in policy.get("allowed_roots", []):
        roots_list.addItem(r)
    pv.addWidget(roots_list)
    roots_row = QHBoxLayout()

    def add_root():
        path = QFileDialog.getExistingDirectory(win, "Choose folder to share")
        if path and path not in [roots_list.item(i).text()
                                 for i in range(roots_list.count())]:
            roots_list.addItem(path)

    def remove_root():
        for item in roots_list.selectedItems():
            roots_list.takeItem(roots_list.row(item))

    add_root_btn = QPushButton("Add folder...")
    del_root_btn = QPushButton("Remove selected")
    add_root_btn.clicked.connect(add_root)
    del_root_btn.clicked.connect(remove_root)
    roots_row.addWidget(add_root_btn)
    roots_row.addWidget(del_root_btn)
    roots_row.addStretch(1)
    pv.addLayout(roots_row)
    status_label = QLabel("")
    pv.addWidget(status_label)

    def save_policy_clicked():
        def upd(p):
            p["paused"] = paused_cb.isChecked()
            for cat, (ac, pc) in checks.items():
                p["allow"][cat] = ac.isChecked()
            p["require_approval"] = [c for c, (_a, pc) in checks.items()
                                     if pc.isChecked()]
            p["allowed_roots"] = [roots_list.item(i).text()
                                  for i in range(roots_list.count())]

        edit_policy(data_dir, upd)
        status_label.setText(
            "Saved. The enforcer reads the new policy on Mira's next request.")

    save_btn = QPushButton("Save policy")
    save_btn.clicked.connect(save_policy_clicked)
    pv.addWidget(save_btn)
    tabs.addTab(policy_tab, "Permissions")

    # audit tab ---------------------------------------------------------------
    audit_tab = QWidget()
    av = QVBoxLayout(audit_tab)
    table = QTableWidget(0, 4)
    table.setHorizontalHeaderLabels(["#", "actor", "event", "detail"])
    table.verticalHeader().setVisible(False)
    av.addWidget(table)

    def refresh_audit():
        mem = Memory(memory_path)
        try:
            rows = mem.audit_tail(100)
            rows.reverse()
            table.setRowCount(len(rows))
            for i, r in enumerate(rows):
                table.setItem(i, 0, QTableWidgetItem(str(r["seq"])))
                table.setItem(i, 1, QTableWidgetItem(r["actor"]))
                table.setItem(i, 2, QTableWidgetItem(r["event"]))
                table.setItem(i, 3, QTableWidgetItem(r["detail"][:110]))
            table.resizeColumnsToContents()
        finally:
            mem.close()

    audit_btn_row = QHBoxLayout()
    refresh_btn = QPushButton("Refresh audit log")
    refresh_btn.clicked.connect(refresh_audit)
    verify_label = QLabel("")

    def verify_audit_clicked():
        mem = Memory(memory_path)
        try:
            ok, msg = mem.verify_audit()
        finally:
            mem.close()
        verify_label.setText(f"Audit chain: {'OK' if ok else 'BROKEN'} ({msg})")

    verify_btn = QPushButton("Verify chain")
    verify_btn.clicked.connect(verify_audit_clicked)
    audit_btn_row.addWidget(refresh_btn)
    audit_btn_row.addWidget(verify_btn)
    audit_btn_row.addWidget(verify_label, 1)
    av.addLayout(audit_btn_row)
    tabs.addTab(audit_tab, "Audit log")

    refresh_enforcer_label()
    refresh_audit()
    win.show()
    app.exec()


def _run_gui_tk(data_dir):
    """Minimal fallback if PyQt6 is unavailable (not the primary panel)."""
    import tkinter as tk

    policy_path, _ = _paths(data_dir)
    roots = [PROJECT_ROOT, os.path.join(PROJECT_ROOT, "data")]
    policy = ensure_policy(policy_path, roots)
    root = tk.Tk()
    root.title("Mira Control Panel (Tk fallback - install PyQt6)")
    root.geometry("460x480")
    vars_ = {}
    tk.Label(root, text=f"Policy: {policy_path}", anchor="w").pack(fill="x")
    paused_var = tk.BooleanVar(value=policy["paused"])
    tk.Checkbutton(root, text="Pause Mira (deny everything)",
                   variable=paused_var).pack(anchor="w")
    for cat in CATEGORIES:
        frame = tk.Frame(root)
        allow_v = tk.BooleanVar(value=policy["allow"].get(cat, False))
        appr_v = tk.BooleanVar(value=cat in policy["require_approval"])
        vars_[cat] = (allow_v, appr_v)
        tk.Checkbutton(frame, text=f"{cat:<20} allow",
                       variable=allow_v).pack(side="left")
        tk.Checkbutton(frame, text="needs approval",
                       variable=appr_v).pack(side="left")
        frame.pack(anchor="w")
    sb = tk.Text(root, height=6)
    sb.pack(fill="both", expand=True)

    def save():
        def upd(p):
            p["paused"] = paused_var.get()
            for cat, (av_, _pv) in vars_.items():
                p["allow"][cat] = av_.get()
            p["require_approval"] = [c for c, (_a, pv_) in vars_.items()
                                     if pv_.get()]

        edit_policy(data_dir, upd)
        sb.insert("end", "saved (install PyQt6 for the full panel).\n")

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
