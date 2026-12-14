"""User profile: what Mira has inferred from the space (spec 6.4, 14G).

Dynamic, not a static personality file. Three evidence classes are kept
strictly apart (spec 6.4):

* **stated**     - the user said it ("my name is...", "I like chess").
                   Stored as explicit facts; never overridden by inference.
* **observed**   - a snapshot actually saw it (foreground app = X).
* **inferred**   - repeated observations suggest a pattern (usually codes
                   in the evening). Always carries a confidence and the
                   evidence count, is shown to the user as an inference,
                   and disappears when the evidence does.

Patterns are recomputed from stored snapshots, so deleting snapshots or
facts ("forget that") genuinely changes what Mira believes. Nothing is
inferred from a single sighting.
"""

from __future__ import annotations

from collections import Counter

from .space import friendly_app


def infer_patterns(snapshots):
    """snapshots: newest-first list of snapshot dicts (may be synthetic).

    Returns list of dicts: {key, text, kind='inferred', confidence, evidence}
    """
    patterns = []
    if not snapshots:
        return patterns
    n = len(snapshots)

    apps = Counter()
    hour_apps = {}
    for s in snapshots:
        app = (s.get("foreground") or {}).get("app", "")
        if app:
            apps[app] += 1
            hour_apps.setdefault(s.get("hour", -1), Counter())[app] += 1
    if apps:
        top_app, top_count = apps.most_common(1)[0]
        share = top_count / max(1, sum(apps.values()))
        if n >= 5 and share >= 0.4:
            patterns.append({
                "key": "top_app",
                "text": f"I often see you in {friendly_app(top_app)}",
                "confidence": round(min(0.9, share), 2),
                "evidence": top_count,
            })
    # time-of-day pattern: same app dominating one part of the day
    for label, hours in (("in the evening", range(17, 23)),
                         ("in the morning", range(5, 12)),
                         ("late at night", range(23, 24))):
        c = Counter()
        total = 0
        for s in snapshots:
            if s.get("hour", -1) in hours:
                total += 1
                app = (s.get("foreground") or {}).get("app", "")
                if app:
                    c[app] += 1
        if total >= 4 and c:
            app, cnt = c.most_common(1)[0]
            if cnt / total >= 0.5:
                patterns.append({
                    "key": f"pattern_{label}",
                    # code is a property of how WE classified it - keep generic phrasing
                    "text": f"You seem to mainly use {friendly_app(app)} {label}",
                    "confidence": round(min(0.85, cnt / total), 2),
                    "evidence": cnt,
                })
    # folders: where recent files keep appearing
    folder_hits = Counter()
    for s in snapshots:
        for root in s.get("roots", []):
            for f in root.get("recent", [])[:3]:
                folder_hits[f.rsplit("/", 1)[-1].rsplit("\\", 1)[-1]] += 1
    if folder_hits and n >= 5:
        fname, cnt = folder_hits.most_common(1)[0]
        if cnt >= 3:
            patterns.append({
                "key": "recent_file",
                "text": f"You've been working with files like {fname} lately",
                "confidence": 0.5,
                "evidence": cnt,
            })
    return patterns


def summarize_space(snap, patterns=()):
    """Human, concise summary of a snapshot (+ inferred patterns).

    This is what Mira *says* about the user's space when asked or when
    greeting - grounded in the snapshot, with inferences labelled.
    """
    fg = snap.get("foreground") or {}
    app = friendly_app(fg.get("app", ""))
    title = (fg.get("title") or "").strip()
    lines = []
    if app:
        lines.append(f"You're in {app}" + (f" - '{title}'" if title else "") + ".")
    elif title:
        lines.append(f"Your active window is '{title}'.")
    wins = [w for w in snap.get("windows", []) if w.get("app")]
    others = [friendly_app(w["app"]) for w in wins
              if friendly_app(w["app"]) != app][:4]
    if others:
        lines.append("Also open: " + ", ".join(others) + ".")
    for root in snap.get("roots", []):
        if root.get("exists"):
            kinds = root.get("kinds") or {}
            bits = ", ".join(f"{c} {k}" for k, c in
                             list(kinds.items())[:3])
            lines.append(
                f"{root['root']}: ~{root.get('file_count', 0)} files"
                + (f" ({bits})" if bits else "") + ".")
            for r in root.get("recent", [])[:2]:
                lines.append(f"  recent: {r}")
    idle = snap.get("idle_seconds")
    if idle is not None and idle >= 60:
        lines.append(f"You've been away from the keyboard about {idle // 60} min.")
    for p in patterns[:2]:
        lines.append(f"(Inference, not a fact: {p['text']}.)")
    return lines
