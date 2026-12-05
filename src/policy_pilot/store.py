"""SQLite store: document versions, validity windows, chunks (FTS5), edges, events.

This is the system of record for *which text existed, when it was in force,
and what exactly it said*. LightRAG (see :mod:`policy_pilot.index`) provides
semantic + graph retrieval on top; every hit is mapped back to a row here.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from policy_pilot.config import get_settings

SCHEMA = """
CREATE TABLE IF NOT EXISTS versions (
    vid            TEXT PRIMARY KEY,      -- e.g. 'CPS-SOP-211@2'
    doc_id         TEXT NOT NULL,
    version        INTEGER NOT NULL,
    family         TEXT NOT NULL,         -- lineage key (DOP-211 and CPS-SOP-211 share one)
    title          TEXT,
    doc_type       TEXT,
    source_system  TEXT,
    path           TEXT,                  -- corpus-relative path
    sha256         TEXT,
    effective_from TEXT,                  -- ISO date the version takes effect
    effective_to   TEXT,                  -- ISO date it stopped being in force (exclusive)
    published_on   TEXT,                  -- ISO date the text became known to the bank
    expires_on     TEXT,
    retired_on     TEXT,
    deleted_on     TEXT,
    registry_status TEXT,
    text_status    TEXT,
    location_flag  TEXT,                  -- archive / versions / page-history / shared-drive / ''
    copy_of        TEXT,                  -- vid of the official version this is a copy of
    is_record      INTEGER DEFAULT 0,     -- dated record (memo, email, minutes, report)
    owner          TEXT,
    supersedes     TEXT,
    replaces       TEXT,
    origin         TEXT DEFAULT 'corpus', -- corpus / release-NN
    meta_json      TEXT,
    text           TEXT
);
CREATE INDEX IF NOT EXISTS versions_doc ON versions(doc_id);
CREATE INDEX IF NOT EXISTS versions_family ON versions(family);

CREATE TABLE IF NOT EXISTS chunks (
    chunk_id  INTEGER PRIMARY KEY,
    vid       TEXT NOT NULL,
    ord       INTEGER NOT NULL,
    heading   TEXT,
    text      TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS chunks_vid ON chunks(vid);
CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts USING fts5(
    text, heading, content='chunks', content_rowid='chunk_id', tokenize='porter unicode61'
);

CREATE TABLE IF NOT EXISTS edges (
    src   TEXT NOT NULL,
    dst   TEXT NOT NULL,
    kind  TEXT NOT NULL,   -- supersedes / replaces / copy_of / references / retires / deletes
    note  TEXT,
    PRIMARY KEY (src, dst, kind)
);

CREATE TABLE IF NOT EXISTS change_events (
    event_id     TEXT PRIMARY KEY,
    release      TEXT,
    emitted_at   TEXT,
    action       TEXT,
    doc_id       TEXT,
    version      INTEGER,
    effective_from TEXT,
    target_path  TEXT,
    applied_at   TEXT,
    outcome      TEXT,
    detail       TEXT,
    raw_json     TEXT
);

CREATE TABLE IF NOT EXISTS registry_checks (
    path    TEXT,
    field   TEXT,
    registry_value TEXT,
    document_value TEXT,
    resolution     TEXT
);

CREATE TABLE IF NOT EXISTS kv (
    key   TEXT PRIMARY KEY,
    value TEXT
);
"""


@dataclass
class Version:
    vid: str
    doc_id: str
    version: int
    family: str
    title: str | None
    doc_type: str
    source_system: str | None
    path: str | None
    sha256: str | None
    effective_from: str | None
    effective_to: str | None
    published_on: str | None
    expires_on: str | None
    retired_on: str | None
    deleted_on: str | None
    registry_status: str | None
    text_status: str | None
    location_flag: str | None
    copy_of: str | None
    is_record: int
    owner: str | None
    supersedes: str | None
    replaces: str | None
    origin: str
    meta_json: str | None
    text: str | None

    @classmethod
    def from_row(cls, row: sqlite3.Row) -> Version:
        return cls(**{k: row[k] for k in row.keys()})  # noqa: SIM118 (sqlite3.Row)

    def status_at(self, as_of: date) -> str:
        """Lifecycle state of this version on ``as_of``.

        in_force   - published, effective and not ended
        pending    - published but its effective date is later than as_of
        unknown    - not yet published on as_of (did not exist yet)
        superseded - a later version took effect on or before as_of
        expired    - its own expiry date has passed
        retired    - removed from use (kept for history)
        deleted    - removed by records management
        """
        d = as_of.isoformat()
        if self.deleted_on and self.deleted_on <= d:
            return "deleted"
        if self.published_on and self.published_on > d:
            return "unknown"
        if self.retired_on and self.retired_on <= d:
            return "retired"
        if self.effective_from and self.effective_from > d:
            return "pending"
        if self.effective_to and self.effective_to <= d:
            return "superseded"
        if self.expires_on and self.expires_on < d:
            return "expired"
        return "in_force"

    @property
    def label(self) -> str:
        return f"{self.doc_id} v{self.version}"


class Store:
    def __init__(self, path: Path | None = None) -> None:
        self.path = path or get_settings().store_path
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(self.path), check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.executescript(SCHEMA)

    def close(self) -> None:
        self.conn.close()

    @contextmanager
    def tx(self) -> Iterator[sqlite3.Connection]:
        try:
            yield self.conn
            self.conn.commit()
        except Exception:
            self.conn.rollback()
            raise

    # ------------------------------------------------------------------ kv
    def get_kv(self, key: str, default: str | None = None) -> str | None:
        row = self.conn.execute("SELECT value FROM kv WHERE key=?", (key,)).fetchone()
        return row["value"] if row else default

    def set_kv(self, key: str, value: str) -> None:
        with self.tx() as c:
            c.execute("INSERT OR REPLACE INTO kv(key, value) VALUES (?, ?)", (key, value))

    # ------------------------------------------------------------------ versions
    def upsert_version(self, v: dict) -> None:
        cols = list(v.keys())
        placeholders = ",".join("?" for _ in cols)
        sql = f"INSERT OR REPLACE INTO versions ({','.join(cols)}) VALUES ({placeholders})"
        with self.tx() as c:
            c.execute(sql, [v[k] for k in cols])

    def update_version(self, vid: str, **fields) -> None:
        if not fields:
            return
        sets = ",".join(f"{k}=?" for k in fields)
        with self.tx() as c:
            c.execute(f"UPDATE versions SET {sets} WHERE vid=?", [*fields.values(), vid])

    def get(self, vid: str) -> Version | None:
        row = self.conn.execute("SELECT * FROM versions WHERE vid=?", (vid,)).fetchone()
        return Version.from_row(row) if row else None

    def find(self, doc_id: str, version: int | None = None) -> list[Version]:
        if version is None:
            rows = self.conn.execute(
                "SELECT * FROM versions WHERE doc_id=? ORDER BY version", (doc_id,)
            ).fetchall()
        else:
            rows = self.conn.execute(
                "SELECT * FROM versions WHERE doc_id=? AND version=? ORDER BY copy_of IS NOT NULL",
                (doc_id, version),
            ).fetchall()
        return [Version.from_row(r) for r in rows]

    def family(self, family: str) -> list[Version]:
        rows = self.conn.execute(
            "SELECT * FROM versions WHERE family=? ORDER BY effective_from, version", (family,)
        ).fetchall()
        return [Version.from_row(r) for r in rows]

    def all_versions(self, include_text: bool = False) -> list[Version]:
        cols = "*" if include_text else "*, NULL AS text_placeholder"
        rows = self.conn.execute(f"SELECT {cols} FROM versions ORDER BY doc_id, version").fetchall()
        out = []
        for r in rows:
            d = {k: r[k] for k in r.keys() if k != "text_placeholder"}  # noqa: SIM118
            if not include_text:
                d["text"] = None
            out.append(Version(**d))
        return out

    def by_path(self, path: str) -> list[Version]:
        rows = self.conn.execute("SELECT * FROM versions WHERE path=?", (path,)).fetchall()
        return [Version.from_row(r) for r in rows]

    # ------------------------------------------------------------------ chunks
    def replace_chunks(self, vid: str, chunks: Iterable[tuple[str, str]]) -> None:
        with self.tx() as c:
            old = c.execute(
                "SELECT chunk_id, text, heading FROM chunks WHERE vid=?", (vid,)
            ).fetchall()
            for r in old:
                c.execute(
                    "INSERT INTO chunks_fts(chunks_fts, rowid, text, heading) VALUES('delete', ?, ?, ?)",
                    (r["chunk_id"], r["text"], r["heading"]),
                )
            c.execute("DELETE FROM chunks WHERE vid=?", (vid,))
            for i, (heading, text) in enumerate(chunks):
                cur = c.execute(
                    "INSERT INTO chunks(vid, ord, heading, text) VALUES (?,?,?,?)",
                    (vid, i, heading, text),
                )
                c.execute(
                    "INSERT INTO chunks_fts(rowid, text, heading) VALUES (?,?,?)",
                    (cur.lastrowid, text, heading),
                )

    def fts(self, query: str, limit: int = 40) -> list[sqlite3.Row]:
        return self.conn.execute(
            """SELECT c.chunk_id, c.vid, c.ord, c.heading, c.text, bm25(chunks_fts) AS score
               FROM chunks_fts JOIN chunks c ON c.chunk_id = chunks_fts.rowid
               WHERE chunks_fts MATCH ? ORDER BY score LIMIT ?""",
            (query, limit),
        ).fetchall()

    def chunks_for(self, vid: str) -> list[sqlite3.Row]:
        return self.conn.execute("SELECT * FROM chunks WHERE vid=? ORDER BY ord", (vid,)).fetchall()

    # ------------------------------------------------------------------ edges
    def add_edge(self, src: str, dst: str, kind: str, note: str | None = None) -> None:
        with self.tx() as c:
            c.execute(
                "INSERT OR REPLACE INTO edges(src, dst, kind, note) VALUES (?,?,?,?)",
                (src, dst, kind, note),
            )

    def edges_for(self, node: str) -> list[sqlite3.Row]:
        return self.conn.execute(
            "SELECT * FROM edges WHERE src=? OR dst=? ORDER BY kind", (node, node)
        ).fetchall()

    # ------------------------------------------------------------------ events
    def record_event(self, row: dict) -> None:
        cols = list(row.keys())
        with self.tx() as c:
            c.execute(
                f"INSERT OR REPLACE INTO change_events ({','.join(cols)}) "
                f"VALUES ({','.join('?' for _ in cols)})",
                [
                    row[k] if not isinstance(row[k], dict | list) else json.dumps(row[k])
                    for k in cols
                ],
            )

    def event_applied(self, event_id: str) -> bool:
        row = self.conn.execute(
            "SELECT outcome FROM change_events WHERE event_id=?", (event_id,)
        ).fetchone()
        return bool(row) and row["outcome"] not in (None, "failed")

    def events(self) -> list[sqlite3.Row]:
        return self.conn.execute(
            "SELECT * FROM change_events ORDER BY release, emitted_at, event_id"
        ).fetchall()
