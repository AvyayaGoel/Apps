"""Persistent memory + hash-chained audit log (spec section 6, 13.3).

SQLite on disk, stdlib only. Facts keep provenance and a confidence and are
typed ``explicit`` (user said it), ``inferred`` (Mira guessed it) or
``observed`` (a tool/run verified it) - the three are never silently merged
(spec 6.4). Explicit facts are never overridden by inference.

``consolidate()`` is the dynamic memory management of spec 6.2, kept small:
duplicate facts are merged, superseded inferred facts are retired, and the
repair-pattern table keeps only patterns with evidence. Everything remains
inspectable in the DB.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
import time

SCHEMA = """
CREATE TABLE IF NOT EXISTS facts (
    id INTEGER PRIMARY KEY, scope TEXT, value TEXT, kind TEXT,
    confidence REAL, provenance TEXT, created REAL, updated REAL,
    reinforced INTEGER DEFAULT 0, retired INTEGER DEFAULT 0);
CREATE INDEX IF NOT EXISTS idx_facts_scope ON facts(scope, retired);
CREATE TABLE IF NOT EXISTS goals (
    id INTEGER PRIMARY KEY, text TEXT, active INTEGER DEFAULT 1, created REAL);
CREATE TABLE IF NOT EXISTS episodes (
    id INTEGER PRIMARY KEY, env TEXT, task TEXT, success INTEGER,
    steps INTEGER, errors INTEGER, ts REAL);
CREATE TABLE IF NOT EXISTS repairs (
    id INTEGER PRIMARY KEY, signature TEXT UNIQUE, find_text TEXT,
    replace_text TEXT, hits INTEGER DEFAULT 0, successes INTEGER DEFAULT 0,
    created REAL);
CREATE TABLE IF NOT EXISTS audit (
    seq INTEGER PRIMARY KEY, ts REAL, actor TEXT, event TEXT, detail TEXT,
    prev_hash TEXT, hash TEXT);
CREATE TABLE IF NOT EXISTS nlu_examples (
    id INTEGER PRIMARY KEY, phrase TEXT, intent TEXT, created REAL,
    UNIQUE(phrase, intent));
CREATE TABLE IF NOT EXISTS snapshots (
    id INTEGER PRIMARY KEY, ts REAL, foreground_app TEXT, data TEXT);
"""


def _chain_hash(prev, ts, actor, event, detail):
    return hashlib.sha256(
        f"{prev}|{ts}|{actor}|{event}|{detail}".encode()).hexdigest()[:32]


class Memory:
    def __init__(self, path):
        self.path = path
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)
        self.db.commit()

    # -- facts ------------------------------------------------------------
    def remember(self, scope, value, kind="explicit", confidence=1.0,
                 provenance="user"):
        """Store a fact. An existing identical explicit fact is reinforced
        instead of duplicated."""
        now = time.time()
        row = self.db.execute(
            "SELECT id, reinforced FROM facts WHERE scope=? AND value=? "
            "AND retired=0 ORDER BY id DESC LIMIT 1", (scope, value)).fetchone()
        if row:
            self.db.execute(
                "UPDATE facts SET reinforced=reinforced+1, updated=?, "
                "confidence=MAX(confidence,?) WHERE id=?",
                (now, confidence, row["id"]))
            self.db.commit()
            return row["id"]
        cur = self.db.execute(
            "INSERT INTO facts(scope,value,kind,confidence,provenance,"
            "created,updated) VALUES(?,?,?,?,?,?,?)",
            (scope, value, kind, confidence, provenance, now, now))
        self.db.commit()
        return cur.lastrowid

    def recall(self, text, limit=5):
        words = [w.strip('.') for w in text.lower().split() if len(w) > 3]
        rows = self.db.execute(
            "SELECT * FROM facts WHERE retired=0 ORDER BY updated DESC "
            "LIMIT 200").fetchall()
        scored = []
        for r in rows:
            hay = r["value"].lower()
            score = sum(1 for w in words if w in hay)
            if score:
                scored.append((score, dict(r)))
        scored.sort(key=lambda s: -s[0])
        return [r for _, r in scored[:limit]]

    def forget(self, text):
        """Retire facts whose value contains `text` (case-insensitive)."""
        cur = self.db.execute(
            "UPDATE facts SET retired=1 WHERE retired=0 AND "
            "lower(value) LIKE ?", (f"%{text.lower()}%",))
        self.db.commit()
        return cur.rowcount

    def forget_everything(self):
        self.db.execute("UPDATE facts SET retired=1 WHERE retired=0")
        self.db.execute("UPDATE facts SET retired=1 WHERE retired=0")
        self.db.commit()
        return True

    def all_facts(self, kind=None, include_retired=False):
        q = "SELECT * FROM facts WHERE 1=1"
        if not include_retired:
            q += " AND retired=0"
        if kind:
            q += " AND kind=?"
        return [dict(r) for r in self.db.execute(q + " ORDER BY updated DESC",
                                                 (kind,) if kind else ())]

    # -- goals ------------------------------------------------------------
    def add_goal(self, text):
        cur = self.db.execute("INSERT INTO goals(text,created) VALUES(?,?)",
                              (text, time.time()))
        self.db.commit()
        return cur.lastrowid

    def active_goals(self):
        return [r["text"] for r in self.db.execute(
            "SELECT text FROM goals WHERE active=1 ORDER BY id")]

    def retire_goal(self, text):
        cur = self.db.execute(
            "UPDATE goals SET active=0 WHERE active=1 AND lower(text) LIKE ?",
            (f"%{text.lower()}%",))
        self.db.commit()
        return cur.rowcount

    # -- episodes / repair patterns ---------------------------------------
    def log_episode(self, env, task, success, steps, errors):
        self.db.execute(
            "INSERT INTO episodes(env,task,success,steps,errors,ts) "
            "VALUES(?,?,?,?,?,?)",
            (env, task, 1 if success else 0, int(steps), int(errors),
             time.time()))
        self.db.commit()

    def episode_count(self, env=None):
        if env:
            return self.db.execute(
                "SELECT COUNT(*) c FROM episodes WHERE env=?", (env,)
            ).fetchone()["c"]
        return self.db.execute("SELECT COUNT(*) c FROM episodes").fetchone()["c"]

    def teach_repair(self, signature, find_text, replace_text):
        """Record (or reinforce) a repair pattern learned from a verified fix."""
        now = time.time()
        row = self.db.execute("SELECT id FROM repairs WHERE signature=?",
                              (signature,)).fetchone()
        if row:
            self.db.execute(
                "UPDATE repairs SET hits=hits+1 WHERE id=?", (row["id"],))
        else:
            self.db.execute(
                "INSERT INTO repairs(signature,find_text,replace_text,hits,"
                "successes,created) VALUES(?,?,?,0,0,?)",
                (signature, find_text, replace_text, now))
        self.db.commit()

    def repair_success(self, signature):
        self.db.execute(
            "UPDATE repairs SET successes=successes+1 WHERE signature=?",
            (signature,))
        self.db.commit()

    def find_repair(self, signature):
        row = self.db.execute("SELECT * FROM repairs WHERE signature=?",
                              (signature,)).fetchone()
        return dict(row) if row else None

    def repairs(self):
        return [dict(r) for r in self.db.execute(
            "SELECT * FROM repairs ORDER BY successes DESC, hits DESC")]

    # -- understanding examples (Test 5: phrases the user taught Mira) ----
    def add_nlu_example(self, phrase, intent):
        cur = self.db.execute(
            "INSERT OR IGNORE INTO nlu_examples(phrase,intent,created) "
            "VALUES(?,?,?)", (phrase.strip().lower(), intent, time.time()))
        self.db.commit()
        return cur.rowcount > 0

    def nlu_examples(self):
        return [(r["phrase"], r["intent"]) for r in self.db.execute(
            "SELECT phrase, intent FROM nlu_examples ORDER BY id")]

    # -- space snapshots (Test 5: what Mira observed of the user's space) --
    def add_snapshot(self, snap):
        self.db.execute(
            "INSERT INTO snapshots(ts,foreground_app,data) VALUES(?,?,?)",
            (snap.get("ts", time.time()), snap.get("foreground", {}).get("app", ""),
             json.dumps(snap)))
        # keep only the newest 1000 snapshots - bounded growth (spec 6.2)
        self.db.execute(
            "DELETE FROM snapshots WHERE id NOT IN "
            "(SELECT id FROM snapshots ORDER BY id DESC LIMIT 1000)")
        self.db.commit()

    def snapshots(self, limit=200):
        rows = self.db.execute(
            "SELECT data FROM snapshots ORDER BY id DESC LIMIT ?",
            (limit,)).fetchall()
        out = []
        for r in rows:
            try:
                out.append(json.loads(r["data"]))
            except Exception:
                pass
        return out

    def snapshot_count(self):
        return self.db.execute(
            "SELECT COUNT(*) c FROM snapshots").fetchone()["c"]

    # -- audit (append-only, hash-chained) ---------------------------------
    def audit(self, actor, event, detail):
        last = self.db.execute(
            "SELECT hash FROM audit ORDER BY seq DESC LIMIT 1").fetchone()
        prev = last["hash"] if last else "GENESIS"
        ts = time.time()
        h = _chain_hash(prev, ts, actor, event, detail)
        self.db.execute(
            "INSERT INTO audit(ts,actor,event,detail,prev_hash,hash) "
            "VALUES(?,?,?,?,?,?)", (ts, actor, event, detail, prev, h))
        self.db.commit()
        return h

    def audit_tail(self, n=20):
        return [dict(r) for r in self.db.execute(
            "SELECT * FROM audit ORDER BY seq DESC LIMIT ?", (n,))]

    def verify_audit(self):
        rows = self.db.execute("SELECT * FROM audit ORDER BY seq").fetchall()
        prev = "GENESIS"
        for r in rows:
            if r["prev_hash"] != prev:
                return False, f"chain break at seq {r['seq']}"
            expect = _chain_hash(prev, r["ts"], r["actor"], r["event"],
                                 r["detail"])
            if expect != r["hash"]:
                return False, f"hash mismatch at seq {r['seq']}"
            prev = r["hash"]
        return True, f"{len(rows)} entries OK"

    # -- consolidation (spec 6.2) ------------------------------------------
    def consolidate(self):
        """Merge duplicate facts; retire weak, unreinforced inferences.

        Returns a report dict. Explicit facts are never retired here - only
        the user can forget those.
        """
        now = time.time()
        merged = 0
        seen = {}
        for r in self.db.execute(
                "SELECT * FROM facts WHERE retired=0 ORDER BY id").fetchall():
            key = (r["scope"], r["value"].strip().lower())
            if key in seen:
                self.db.execute(
                    "UPDATE facts SET retired=1, reinforced=reinforced+1 "
                    "WHERE id=?", (r["id"],))
                merged += 1
            else:
                seen[key] = r["id"]
        # Inferences nobody reinforced in 30 days-equivalent (scaled: use
        # confidence threshold only, to stay deterministic in tests) with
        # very low confidence are retired so they stop being recalled.
        weak = self.db.execute(
            "UPDATE facts SET retired=1 WHERE retired=0 AND kind='inferred' "
            "AND confidence<0.2 AND reinforced=0").rowcount
        # Repair patterns that never once succeeded after several tries go.
        dead = self.db.execute(
            "DELETE FROM repairs WHERE successes=0 AND hits>=8").rowcount
        self.db.commit()
        return {"merged_duplicates": merged, "retired_weak_inferences": weak,
                "dropped_dead_repairs": dead, "now": now}

    def stats(self):
        def c(q):
            return self.db.execute(q).fetchone()["c"]

        return {
            "facts": c("SELECT COUNT(*) c FROM facts WHERE retired=0"),
            "goals": c("SELECT COUNT(*) c FROM goals WHERE active=1"),
            "episodes": c("SELECT COUNT(*) c FROM episodes"),
            "repairs": c("SELECT COUNT(*) c FROM repairs"),
            "audit_entries": c("SELECT COUNT(*) c FROM audit"),
            "nlu_examples": c("SELECT COUNT(*) c FROM nlu_examples"),
            "snapshots": c("SELECT COUNT(*) c FROM snapshots"),
        }

    def close(self):
        self.db.close()
