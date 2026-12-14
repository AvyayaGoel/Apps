"""Persistent memory: facts with provenance, taught replies, rules, habits, task history."""
import re
import sqlite3
import time

STOP = {"the", "a", "an", "to", "of", "is", "it", "i", "you", "my", "me", "and", "in", "on", "that"}

SCHEMA = """
CREATE TABLE IF NOT EXISTS facts(
    id INTEGER PRIMARY KEY, relation TEXT, value TEXT, vkey TEXT, multi INTEGER,
    kind TEXT, confidence REAL, source TEXT, updated REAL, UNIQUE(relation, vkey));
CREATE TABLE IF NOT EXISTS taught(trigger TEXT PRIMARY KEY, reply TEXT, uses INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS rules(
    id INTEGER PRIMARY KEY, what TEXT, window TEXT, active INTEGER DEFAULT 1,
    exception_day TEXT, created REAL, source TEXT);
CREATE TABLE IF NOT EXISTS habits(key TEXT PRIMARY KEY, label TEXT, n INTEGER, suppressed INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS runs(id INTEGER PRIMARY KEY, goal TEXT, app TEXT, clicks INTEGER, t REAL);
"""


def words(text):
    return [w for w in re.findall(r"[a-z0-9']+", text.lower()) if w not in STOP]


class Memory:
    def __init__(self, path):
        self.db = sqlite3.connect(path)
        self.db.executescript(SCHEMA)

    # ---- facts (what the user told me, or what I inferred) -----------------
    def set_fact(self, relation, value, kind="stated", source="", multi=False, conf=1.0):
        """Returns ('new'|'same'|'changed', old_value). Inference never overrides a stated fact."""
        vkey = value.lower() if multi else ""
        row = self.db.execute("SELECT id, value, kind FROM facts WHERE relation=? AND vkey=?",
                              (relation, vkey)).fetchone()
        now = time.time()
        if row is None:
            self.db.execute("INSERT INTO facts(relation,value,vkey,multi,kind,confidence,source,updated)"
                            " VALUES(?,?,?,?,?,?,?,?)",
                            (relation, value, vkey, int(multi), kind, conf, source[:200], now))
            self.db.commit()
            return "new", None
        fid, old, old_kind = row
        if old_kind == "stated" and kind == "inferred":
            return "same", old
        self.db.execute("UPDATE facts SET value=?, kind=?, confidence=?, source=?, updated=? WHERE id=?",
                        (value, kind, conf, source[:200], now, fid))
        self.db.commit()
        return ("same" if old.lower() == value.lower() else "changed"), old

    def lookup(self, relation):
        return self.db.execute(
            "SELECT value, kind, confidence, source, updated FROM facts WHERE relation=? ORDER BY id",
            (relation,)).fetchall()

    def get(self, relation):
        rows = self.lookup(relation)
        return rows[0] if rows else None

    def remove_value(self, relation, value):
        n = self.db.execute("DELETE FROM facts WHERE relation=? AND vkey=?",
                            (relation, value.lower())).rowcount
        self.db.commit()
        return n

    def facts(self):
        return self.db.execute(
            "SELECT relation, value, kind, confidence, source, updated FROM facts ORDER BY id").fetchall()

    def search(self, text):
        want = words(text)
        rows = self.facts()
        hit = [r for r in rows if want and all(w in (r[0] + " " + r[1]).lower() for w in want)]
        return hit or [r for r in rows if any(w in (r[0] + " " + r[1]).lower() for w in want)]

    def forget(self, text):
        t = text.lower().strip()
        want = words(t)
        n = 0
        for fid, rel, val in self.db.execute("SELECT id, relation, value FROM facts").fetchall():
            hay = (rel + " " + val).lower()
            if t in hay or (want and all(w in hay for w in want)):
                self.db.execute("DELETE FROM facts WHERE id=?", (fid,))
                n += 1
        n += self.db.execute("DELETE FROM taught WHERE trigger LIKE ? OR lower(reply) LIKE ?",
                             (f"%{t}%", f"%{t}%")).rowcount
        self.db.execute("UPDATE habits SET suppressed=1 WHERE lower(label) LIKE ?", (f"%{t}%",))
        self.db.commit()
        return n

    def wipe(self):
        for table in ("facts", "taught", "rules", "habits"):
            self.db.execute(f"DELETE FROM {table}")
        self.db.commit()

    # ---- taught replies --------------------------------------------------
    def teach(self, trigger, reply):
        self.db.execute("INSERT INTO taught(trigger, reply) VALUES(?,?) "
                        "ON CONFLICT(trigger) DO UPDATE SET reply=excluded.reply", (trigger, reply))
        self.db.commit()

    def taught(self):
        return self.db.execute("SELECT trigger, reply FROM taught").fetchall()

    def used(self, trigger):
        self.db.execute("UPDATE taught SET uses = uses + 1 WHERE trigger=?", (trigger,))
        self.db.commit()

    # ---- rules the user asked for -------------------------------------------
    def add_rule(self, what, window, source):
        cur = self.db.execute("INSERT INTO rules(what, window, created, source) VALUES(?,?,?,?)",
                              (what, window, time.time(), source[:200]))
        self.db.commit()
        return cur.lastrowid

    def rules(self):
        return self.db.execute(
            "SELECT id, what, window, exception_day FROM rules WHERE active=1 ORDER BY id").fetchall()

    def remove_rule(self, rid):
        n = self.db.execute("UPDATE rules SET active=0 WHERE id=? AND active=1", (rid,)).rowcount
        self.db.commit()
        return n

    def set_exception(self, rid, day):
        self.db.execute("UPDATE rules SET exception_day=? WHERE id=?", (day, rid))
        self.db.commit()

    # ---- habits and task history ---------------------------------------------
    def bump(self, key, label):
        self.db.execute("INSERT INTO habits(key, label, n) VALUES(?,?,1) "
                        "ON CONFLICT(key) DO UPDATE SET n = n + 1", (key, label))
        self.db.commit()
        n, sup = self.db.execute("SELECT n, suppressed FROM habits WHERE key=?", (key,)).fetchone()
        return 0 if sup else n

    def add_run(self, goal, app, clicks):
        self.db.execute("INSERT INTO runs(goal, app, clicks, t) VALUES(?,?,?,?)",
                        (goal, app, clicks, time.time()))
        self.db.commit()

    def runs(self, goal=None):
        if goal:
            return self.db.execute("SELECT goal, app, clicks FROM runs WHERE goal=? ORDER BY id",
                                   (goal,)).fetchall()
        return self.db.execute("SELECT goal, app, clicks FROM runs ORDER BY id").fetchall()
