"""Tiny SQLite cache.

Personal-tool scope: no migrations framework, no ORM. Just enough to avoid
re-resolving / re-downloading / re-analyzing the same song twice, and to keep a
provenance trail of what each run did.
"""
from __future__ import annotations

import json
import os
import sqlite3
import time
from typing import Optional

_SCHEMA = """
CREATE TABLE IF NOT EXISTS songs (
    query       TEXT PRIMARY KEY,
    title       TEXT,
    artist      TEXT,
    tempo       INTEGER,
    duration_s  REAL,
    mbid        TEXT,
    resolved_at REAL
);
CREATE TABLE IF NOT EXISTS runs (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    query       TEXT,
    outcome     TEXT,          -- 'existing_gp' | 'built_from_tab' | 'failed'
    out_path    TEXT,
    gp_score    REAL,
    rhythm_conf REAL,
    provenance  TEXT,          -- JSON blob
    created_at  REAL
);
"""


class Cache:
    def __init__(self, path: str = "gpforge.db"):
        self.path = path
        self.conn = sqlite3.connect(path)
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(_SCHEMA)
        self.conn.commit()

    # --- songs -----------------------------------------------------------
    def get_song(self, query: str) -> Optional[sqlite3.Row]:
        cur = self.conn.execute("SELECT * FROM songs WHERE query = ?", (query.lower(),))
        return cur.fetchone()

    def put_song(self, query: str, song) -> None:
        self.conn.execute(
            "REPLACE INTO songs(query,title,artist,tempo,duration_s,mbid,resolved_at)"
            " VALUES (?,?,?,?,?,?,?)",
            (query.lower(), song.title, song.artist, song.tempo,
             song.duration_s, song.mbid, time.time()),
        )
        self.conn.commit()

    # --- runs ------------------------------------------------------------
    def log_run(self, query, outcome, out_path, gp_score, rhythm_conf, provenance) -> int:
        cur = self.conn.execute(
            "INSERT INTO runs(query,outcome,out_path,gp_score,rhythm_conf,provenance,created_at)"
            " VALUES (?,?,?,?,?,?,?)",
            (query, outcome, out_path, gp_score, rhythm_conf,
             json.dumps(provenance), time.time()),
        )
        self.conn.commit()
        return cur.lastrowid

    def recent_runs(self, n: int = 10):
        cur = self.conn.execute("SELECT * FROM runs ORDER BY id DESC LIMIT ?", (n,))
        return cur.fetchall()

    def close(self):
        self.conn.close()
