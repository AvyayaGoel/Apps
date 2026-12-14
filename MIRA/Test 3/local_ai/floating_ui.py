"""Small floating assistant window (spec 12), bottom-right, stdlib Tkinter.

Shows status, takes one-line messages, answers concisely via the core.
The Pause button is a *user* control: it edits policy.json the same way
the Control Panel does - the conversational AI path cannot. (Same-user
prototype caveat applies; see README.)
"""

from __future__ import annotations


def launch(core=None):
    import tkinter as tk

    from .control_panel import POLICY_PATH, _policy
    from .enforcer import save_policy
    if core is None:
        from .core import AssistantCore
        core = AssistantCore()

    root = tk.Tk()
    root.title("Local AI")
    root.attributes("-topmost", True)
    try:
        root.attributes("-alpha", 0.95)
    except tk.TclError:
        pass
    w, h = 340, 150
    sw, sh = root.winfo_screenwidth(), root.winfo_screenheight()
    root.geometry(f"{w}x{h}+{sw - w - 12}+{sh - h - 48}")

    status = tk.Label(root, text="starting...", anchor="w", wraplength=w - 16,
                      justify="left")
    status.pack(fill="x", padx=8, pady=(6, 2))
    reply = tk.Label(root, text="", anchor="w", wraplength=w - 16,
                     justify="left", fg="#06402b")
    reply.pack(fill="x", padx=8)
    entry = tk.Entry(root)
    entry.pack(fill="x", padx=8, pady=4)

    def refresh():
        st = core.status()
        paused = "PAUSED" if st["paused"] else "active"
        status.config(
            text=f"{paused} | RAM {st['rss_mb']:.0f} MB (target <100 idle) "
                 f"| transitions {st['learner']['transitions_seen']}")
        root.after(2000, refresh)

    def send(_event=None):
        text = entry.get().strip()
        if not text:
            return
        entry.delete(0, "end")
        reply.config(text=core.handle_message(text))

    def toggle_pause():
        p = _policy()
        p["paused"] = not p.get("paused", False)
        save_policy(POLICY_PATH, p)
        refresh()

    btns = tk.Frame(root)
    tk.Button(btns, text="Send", command=send).pack(side="left", padx=4)
    tk.Button(btns, text="Pause / resume", command=toggle_pause).pack(side="left", padx=4)
    tk.Button(btns, text="Quit", command=root.destroy).pack(side="left", padx=4)
    btns.pack(anchor="w", padx=8, pady=4)
    entry.bind("<Return>", send)
    refresh()
    root.mainloop()


if __name__ == "__main__":
    launch()
