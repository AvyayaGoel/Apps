"""Small floating assistant window (spec 12) - bottom-right Tk window.

Display + conversation only. Its "Pause" button deliberately does NOT
write policy: it asks through the enforcer, which denies policy changes,
and tells the user to use the Control Panel (spec 12.2). Status (paused /
RSS / enforcer reachable) is shown so the user can always tell what Mira
is doing.
"""

from __future__ import annotations


def run(mira, entry_text="", voice_on=False):
    import tkinter as tk

    from .voice import Speaker

    root = tk.Tk()
    root.title("Mira")
    root.geometry("340x190+Nowhere".replace("+Nowhere", ""))
    # bottom-right-ish placement
    root.update_idletasks()
    w, h = 340, 190
    sw, sh = root.winfo_screenwidth(), root.winfo_screenheight()
    root.geometry(f"{w}x{h}+{sw - w - 16}+{sh - h - 48}")
    root.attributes("-topmost", True)

    status = tk.Label(root, text="", anchor="w", justify="left")
    status.pack(fill="x", padx=6, pady=4)
    log = tk.Text(root, height=5, wrap="word")
    log.pack(fill="both", expand=True, padx=6)
    entry = tk.Entry(root)
    entry.pack(fill="x", padx=6, pady=4)
    if entry_text:
        entry.insert(0, entry_text)

    def refresh():
        st = mira.status()
        status.config(text=(
            f"Mira Test 4 | RSS {st['rss_mb']:.0f} MB | "
            f"paused={st['paused']} | enforcer={'up' if st['enforcer_port'] else 'DOWN (deny)'}"))
        root.after(2000, refresh)

    speaker = Speaker()
    if voice_on:
        speaker.start()
    voice_var = tk.BooleanVar(value=voice_on)

    def send(_event=None):
        text = entry.get().strip()
        if not text:
            return
        entry.delete(0, "end")
        reply = mira.handle_message(text)
        log.insert("end", f"you: {text}\nMira: {reply}\n")
        log.see("end")
        if voice_var.get():
            if not speaker.enabled:
                speaker.start()
            speaker.say(reply)

    def ask_pause():
        _allow, reason = mira.request_policy_change("pause (from floating UI)")
        log.insert("end", f"Mira: I can't change my own policy ({reason}). "
                          "Use the Control Panel to pause me.\n")

    entry.bind("<Return>", send)
    tk.Checkbutton(root, text="Speak replies", variable=voice_var).pack(side="left", padx=2)
    tk.Button(root, text="Send", command=send).pack(side="left", padx=6)
    tk.Button(root, text="Request pause (via enforcer)", command=ask_pause).pack(side="left")
    refresh()
    root.mainloop()
