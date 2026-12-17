"""
Structured, ACID-compliant storage for a single vault.

Approach: the vault's SQLite database lives entirely in memory while
unlocked (sqlite3's native `serialize`/`deserialize`, Python 3.11+). On save,
the in-memory DB is serialized to bytes and that blob is AES-256-GCM
encrypted before touching disk. Nothing decrypted ever hits disk except
inside the OS's own page cache for the in-memory DB (unavoidable in any
process), which is a standard, accepted tradeoff for desktop apps.

Every entry row is soft-deleted (deleted_at IS NULL == active) and indexed
for fast search. A rolling backup is taken before every destructive save.
"""
from __future__ import annotations

import glob
import os
import sqlite3
import time
from dataclasses import dataclass, field
from typing import Optional

from constants import BACKUPS_DIR, BACKUP_ROTATION_KEEP, TRASH_AUTO_PURGE_DAYS

SCHEMA = """
CREATE TABLE IF NOT EXISTS entries (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    site            TEXT NOT NULL,
    url             TEXT,
    username        TEXT,
    email           TEXT,
    password        TEXT,
    category        TEXT DEFAULT 'General',
    notes           TEXT,
    favorite        INTEGER NOT NULL DEFAULT 0,
    strength_score  INTEGER NOT NULL DEFAULT 0,
    created_at      REAL NOT NULL,
    updated_at      REAL NOT NULL,
    deleted_at      REAL
);
CREATE INDEX IF NOT EXISTS idx_entries_site ON entries(site);
CREATE INDEX IF NOT EXISTS idx_entries_deleted ON entries(deleted_at);
CREATE INDEX IF NOT EXISTS idx_entries_category ON entries(category);

CREATE TABLE IF NOT EXISTS recovery_codes (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    code_hash   TEXT NOT NULL,
    used        INTEGER NOT NULL DEFAULT 0,
    created_at  REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value TEXT
);
"""


@dataclass
class Entry:
    id: Optional[int]
    site: str
    url: str = ""
    username: str = ""
    email: str = ""
    password: str = ""
    category: str = "General"
    notes: str = ""
    favorite: bool = False
    strength_score: int = 0
    created_at: float = field(default_factory=time.time)
    updated_at: float = field(default_factory=time.time)
    deleted_at: Optional[float] = None


class VaultDatabase:
    """In-memory SQLite database for one unlocked vault."""

    def __init__(self):
        self.conn: Optional[sqlite3.Connection] = None

    # ------------------------------------------------------------------ #
    # Lifecycle
    # ------------------------------------------------------------------ #
    def create_new(self) -> None:
        self.conn = sqlite3.connect(":memory:")
        self.conn.executescript(SCHEMA)
        self.conn.commit()

    def load_from_bytes(self, raw: bytes) -> None:
        self.conn = sqlite3.connect(":memory:")
        self.conn.deserialize(raw)
        # Ensure schema exists / is up to date (idempotent, forward-compatible).
        self.conn.executescript(SCHEMA)
        self.conn.commit()

    def dump_to_bytes(self) -> bytes:
        assert self.conn is not None
        self.conn.commit()
        return self.conn.serialize()

    def close(self) -> None:
        if self.conn is not None:
            self.conn.close()
            self.conn = None

    # ------------------------------------------------------------------ #
    # Entries (CRUD, soft delete)
    # ------------------------------------------------------------------ #
    def add_entry(self, e: Entry) -> int:
        now = time.time()
        cur = self.conn.execute(
            """INSERT INTO entries
               (site, url, username, email, password, category, notes,
                favorite, strength_score, created_at, updated_at, deleted_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,NULL)""",
            (e.site, e.url, e.username, e.email, e.password, e.category,
             e.notes, int(e.favorite), e.strength_score, now, now),
        )
        self.conn.commit()
        return cur.lastrowid

    def update_entry(self, e: Entry) -> None:
        self.conn.execute(
            """UPDATE entries SET site=?, url=?, username=?, email=?, password=?,
               category=?, notes=?, favorite=?, strength_score=?, updated_at=?
               WHERE id=?""",
            (e.site, e.url, e.username, e.email, e.password, e.category,
             e.notes, int(e.favorite), e.strength_score, time.time(), e.id),
        )
        self.conn.commit()

    def soft_delete(self, entry_id: int) -> None:
        self.conn.execute(
            "UPDATE entries SET deleted_at=? WHERE id=?", (time.time(), entry_id)
        )
        self.conn.commit()

    def restore(self, entry_id: int) -> None:
        self.conn.execute(
            "UPDATE entries SET deleted_at=NULL WHERE id=?", (entry_id,)
        )
        self.conn.commit()

    def hard_delete(self, entry_id: int) -> None:
        self.conn.execute("DELETE FROM entries WHERE id=?", (entry_id,))
        self.conn.commit()

    def purge_old_trash(self, days: int = TRASH_AUTO_PURGE_DAYS) -> int:
        cutoff = time.time() - days * 86400
        cur = self.conn.execute(
            "DELETE FROM entries WHERE deleted_at IS NOT NULL AND deleted_at < ?",
            (cutoff,),
        )
        self.conn.commit()
        return cur.rowcount

    def set_favorite(self, entry_id: int, favorite: bool) -> None:
        self.conn.execute(
            "UPDATE entries SET favorite=?, updated_at=? WHERE id=?",
            (int(favorite), time.time(), entry_id),
        )
        self.conn.commit()

    def list_active(self, search: str = "", category: str = "All",
                    favorites_only: bool = False, weak_only: bool = False) -> list[Entry]:
        rows = self.conn.execute(
            "SELECT * FROM entries WHERE deleted_at IS NULL ORDER BY site COLLATE NOCASE"
        ).fetchall()
        cols = [d[0] for d in self.conn.execute("SELECT * FROM entries LIMIT 0").description]
        entries = [Entry(**dict(zip(cols, r))) for r in rows]

        if favorites_only:
            entries = [e for e in entries if e.favorite]
        if weak_only:
            entries = [e for e in entries if e.strength_score < 50]
        if category and category != "All":
            entries = [e for e in entries if e.category == category]
        if search:
            entries = [e for e in entries if _fuzzy_match(search.lower(), e.site.lower())
                       or search.lower() in e.username.lower()]
        return entries

    def list_trash(self) -> list[Entry]:
        rows = self.conn.execute(
            "SELECT * FROM entries WHERE deleted_at IS NOT NULL ORDER BY deleted_at DESC"
        ).fetchall()
        cols = [d[0] for d in self.conn.execute("SELECT * FROM entries LIMIT 0").description]
        return [Entry(**dict(zip(cols, r))) for r in rows]

    def categories(self) -> list[str]:
        rows = self.conn.execute(
            "SELECT DISTINCT category FROM entries WHERE deleted_at IS NULL ORDER BY category"
        ).fetchall()
        return [r[0] for r in rows]

    # ------------------------------------------------------------------ #
    # Recovery codes
    # ------------------------------------------------------------------ #
    def store_recovery_codes(self, hashes: list[str]) -> None:
        self.conn.execute("DELETE FROM recovery_codes")
        now = time.time()
        self.conn.executemany(
            "INSERT INTO recovery_codes (code_hash, used, created_at) VALUES (?,0,?)",
            [(h, now) for h in hashes],
        )
        self.conn.commit()

    def unused_recovery_hashes(self) -> list[tuple[int, str]]:
        rows = self.conn.execute(
            "SELECT id, code_hash FROM recovery_codes WHERE used=0"
        ).fetchall()
        return [(r[0], r[1]) for r in rows]

    def mark_recovery_code_used(self, code_id: int) -> None:
        self.conn.execute("UPDATE recovery_codes SET used=1 WHERE id=?", (code_id,))
        self.conn.commit()

    # ------------------------------------------------------------------ #
    # Meta key/value
    # ------------------------------------------------------------------ #
    def set_meta(self, key: str, value: str) -> None:
        self.conn.execute(
            "INSERT INTO meta (key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (key, value),
        )
        self.conn.commit()

    def get_meta(self, key: str, default: str = "") -> str:
        row = self.conn.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
        return row[0] if row else default


def _fuzzy_match(needle: str, haystack: str) -> bool:
    """Subsequence-based fuzzy match, e.g. 'fb' matches 'facebook'."""
    if not needle:
        return True
    it = iter(haystack)
    return all(ch in it for ch in needle)


# --------------------------------------------------------------------- #
# Backup rotation (encrypted blobs, applied to the *ciphertext* files)
# --------------------------------------------------------------------- #
def rotate_backup(vault_path: str, ciphertext_blob: bytes) -> None:
    """Write a timestamped backup of the current encrypted vault before
    overwriting it, then prune old backups beyond the retention count."""
    os.makedirs(BACKUPS_DIR, exist_ok=True)
    base = os.path.basename(vault_path)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    backup_path = os.path.join(BACKUPS_DIR, f"{base}.{stamp}.bak")
    with open(backup_path, "wb") as f:
        f.write(ciphertext_blob)

    existing = sorted(
        glob.glob(os.path.join(BACKUPS_DIR, f"{base}.*.bak")),
        key=os.path.getmtime,
        reverse=True,
    )
    for old in existing[BACKUP_ROTATION_KEEP:]:
        try:
            os.remove(old)
        except OSError:
            pass
