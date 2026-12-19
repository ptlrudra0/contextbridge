"""SQLite storage layer: schema, connection helpers, default paths."""

from __future__ import annotations

import os
import sqlite3
from pathlib import Path

DEFAULT_DIR = Path(os.environ.get("CONTEXTBRIDGE_HOME", Path.home() / ".contextbridge"))
DEFAULT_DB = DEFAULT_DIR / "contextbridge.db"

SCHEMA = """
PRAGMA journal_mode = WAL;

CREATE TABLE IF NOT EXISTS projects (
    id          TEXT PRIMARY KEY,
    name        TEXT NOT NULL UNIQUE COLLATE NOCASE,
    description TEXT NOT NULL DEFAULT '',
    created_at  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS items (
    id         TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    kind       TEXT NOT NULL DEFAULT 'note',
    title      TEXT NOT NULL,
    body       TEXT NOT NULL,
    tags       TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS embeddings (
    item_id TEXT PRIMARY KEY REFERENCES items(id) ON DELETE CASCADE,
    model   TEXT NOT NULL,
    dim     INTEGER NOT NULL,
    norm    REAL NOT NULL,
    vector  BLOB NOT NULL
);

CREATE TABLE IF NOT EXISTS shares (
    id              TEXT PRIMARY KEY,
    item_id         TEXT NOT NULL REFERENCES items(id) ON DELETE CASCADE,
    from_project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    to_project_id   TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    note            TEXT NOT NULL DEFAULT '',
    created_at      TEXT NOT NULL,
    UNIQUE (item_id, to_project_id)
);

CREATE TABLE IF NOT EXISTS searches (
    id           TEXT PRIMARY KEY,
    project_id   TEXT NOT NULL,
    query        TEXT NOT NULL,
    result_count INTEGER NOT NULL,
    created_at   TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_items_project ON items(project_id);
CREATE INDEX IF NOT EXISTS idx_shares_to ON shares(to_project_id);

CREATE TABLE IF NOT EXISTS capture_dedupe (
    fingerprint TEXT PRIMARY KEY,
    item_id TEXT NOT NULL REFERENCES items(id) ON DELETE CASCADE,
    captured_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_capture_dedupe_time ON capture_dedupe(captured_at);
"""


def db_path(explicit: str | os.PathLike | None = None) -> Path:
    """Resolve the database file: explicit argument, then env, then default."""
    if explicit:
        return Path(explicit).expanduser()
    env = os.environ.get("CONTEXTBRIDGE_DB")
    if env:
        return Path(env).expanduser()
    return DEFAULT_DB


def connect(path: str | os.PathLike | None = None) -> sqlite3.Connection:
    """Open a connection with foreign keys on and rows as dicts."""
    p = db_path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(str(p), timeout=15)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    con.execute("PRAGMA journal_mode = WAL")
    return con


def init(path: str | os.PathLike | None = None) -> Path:
    """Create the schema if needed and return the database path."""
    p = db_path(path)
    con = connect(p)
    try:
        con.executescript(SCHEMA)
        con.commit()
    finally:
        con.close()
    return p
