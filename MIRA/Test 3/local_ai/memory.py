"""Persistent memory on disk (spec section 6) + hash-chained audit log (13.3).

SQLite via the stdlib. Facts carry kind (explicit / observed / inferred),
confidence and provenance so the system can tell a stated fact from a guess
(spec 6.4) and so contradictions can be resolved by evidence, not volume.
The audit log is append-only with a hash chain: editing a past entry breaks
every later hash, which is how tampering is detected.
"""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import time

SCHEMA = """
CREATE TABLE IF NOT EXISTS facts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    kind TEXT NOT NULL,              -- explicit | observed | inferred
    key TEXT NOT NULL,
    value TEXT NOT NULL,
    confidence REAL NOT NULL DEFAULT 1.0,
    provenance TEXT NOT NULL DEFAULT '',
    created REAL NOT NULL,
    updated REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS goals (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    text TEXT NOT NULL,
    active INTEGER NOT NULL DEFAULT 1,
    created REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS episodes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    env TEXT NOT NULL, task TEXT NOT NULL,
    success INTEGER NOT NULL, steps INTEGER NOT NULL, errors INTEGER NOT NULL,
    created REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS audit (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    ts REAL NOT NULL, actor TEXT NOT NULL, action TEXT NOT NULL,
    detail TEXT NOT NULL, prev_hash TEXT NOT NULL, hash TEXT NOT NULL
);
"""


class Memory:
    def __init__(self, path):
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        self.path = path
        self.db = sqlite3.connect(path)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)
        self.db.commit()

    def close(self):
        self.db.close()

    # -- facts -----------------------------------------------------------
    def remember(self, key, value, kind="explicit", confidence=1.0, provenance="user"):
        now = time.time()
        self.db.execute(
            "INSERT INTO facts(kind,key,value,confidence,provenance,created,updated)"
            " VALUES(?,?,?,?,?,?,?)",
            (kind, key, value, confidence, provenance, now, now))
        self.db.commit()

    def recall(self, query, limit=5):
        words = [w for w in query.lower().split() if len(w) > 2]
        rows = self.db.execute("SELECT * FROM facts ORDER BY confidence DESC").fetchall()
        scored = []
        for r in rows:
            hay = f"{r['key']} {r['value']}".lower()
            score = sum(1 for w in words if w in hay)
            if score:
                scored.append((score, r))
        scored.sort(key=lambda s: -s[0])
        return [dict(r) for _, r in scored[:limit]]

    def forget(self, text):
        cur = self.db.execute(
            "DELETE FROM facts WHERE key LIKE ? OR value LIKE ?",
            (f"%{text}%", f"%{text}%"))
        self.db.commit()
        return cur.rowcount

    # -- goals -----------------------------------------------------------
    def add_goal(self, text):
        self.db.execute("INSERT INTO goals(text,created) VALUES(?,?)",
                        (text, time.time()))
        self.db.commit()

    def active_goals(self):
        rows = self.db.execute(
            "SELECT text FROM goals WHERE active=1 ORDER BY id").fetchall()
        return [r["text"] for r in rows]

    def drop_goal(self, text):
        cur = self.db.execute(
            "UPDATE goals SET active=0 WHERE text LIKE ?", (f"%{text}%",))
        self.db.commit()
        return cur.rowcount

    # -- episodes --------------------------------------------------------
    def log_episode(self, env, task, success, steps, errors):
        self.db.execute(
            "INSERT INTO episodes(env,task,success,steps,errors,created)"
            " VALUES(?,?,?,?,?,?)",
            (env, task, 1 if success else 0, steps, errors, time.time()))
        self.db.commit()

    # -- audit -----------------------------------------------------------
    def audit(self, actor, action, detail=""):
        row = self.db.execute(
            "SELECT hash FROM audit ORDER BY seq DESC LIMIT 1").fetchone()
        prev = row["hash"] if row else "GENESIS"
        ts = time.time()
        payload = f"{prev}|{ts}|{actor}|{action}|{detail}"
        h = hashlib.sha256(payload.encode()).hexdigest()
        self.db.execute(
            "INSERT INTO audit(ts,actor,action,detail,prev_hash,hash)"
            " VALUES(?,?,?,?,?,?)", (ts, actor, action, detail, prev, h))
        self.db.commit()
        return h

    def verify_audit(self):
        rows = self.db.execute("SELECT * FROM audit ORDER BY seq").fetchall()
        prev = "GENESIS"
        for r in rows:
            payload = f"{prev}|{r['ts']}|{r['actor']}|{r['action']}|{r['detail']}"
            if hashlib.sha256(payload.encode()).hexdigest() != r["hash"] \
                    or r["prev_hash"] != prev:
                return False, r["seq"]
            prev = r["hash"]
        return True, len(rows)

    def recent_audit(self, limit=10):
        rows = self.db.execute(
            "SELECT * FROM audit ORDER BY seq DESC LIMIT ?", (limit,)).fetchall()
        return [dict(r) for r in rows]

    # -- dynamic management (spec 6.2) -----------------------------------
    def consolidate(self):
        """Merge duplicate facts, drop long-dead low-confidence inferences."""
        merged = 0
        rows = self.db.execute(
            "SELECT key,value,kind,MAX(confidence) AS conf,COUNT(*) AS n"
            " FROM facts GROUP BY key,value,kind HAVING n>1").fetchall()
        for r in rows:
            self.db.execute(
                "DELETE FROM facts WHERE key=? AND value=? AND kind=?",
                (r["key"], r["value"], r["kind"]))
            self.remember(r["key"], r["value"], r["kind"], r["conf"],
                          provenance="consolidated")
            merged += 1
        stale = self.db.execute(
            "DELETE FROM facts WHERE kind='inferred' AND confidence<0.2"
            " AND updated < ?", (time.time() - 30 * 86400,)).rowcount
        self.db.commit()
        return {"merged_groups": merged, "expired_inferred": stale}

    def stats(self):
        out = {}
        for t in ("facts", "goals", "episodes", "audit"):
            out[t] = self.db.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
        out["db_bytes"] = os.path.getsize(self.path) if os.path.exists(self.path) else 0
        out["audit_ok"] = self.verify_audit()[0]
        return out


def facts_to_json(memory):
    return json.dumps(memory.stats(), indent=2)
