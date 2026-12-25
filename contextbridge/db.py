"""SQLite storage layer: schema, additive migrations, connection helpers."""

from __future__ import annotations

import os
import sqlite3
from pathlib import Path

DEFAULT_DIR = Path(os.environ.get("CONTEXTBRIDGE_HOME", Path.home() / ".contextbridge"))
DEFAULT_DB = DEFAULT_DIR / "contextbridge.db"

# New columns are listed here so the same list drives CREATE TABLE (fresh DBs)
# and ALTER TABLE (existing DBs, in place, nothing dropped).
PROJECT_EXTRA_COLUMNS = [
    ("keywords", "TEXT NOT NULL DEFAULT ''"),
    ("auto_capture", "INTEGER NOT NULL DEFAULT 1"),
    ("allowed_sources", "TEXT NOT NULL DEFAULT ''"),
]

ITEM_EXTRA_COLUMNS = [
    ("status", "TEXT NOT NULL DEFAULT 'user_note'"),
    ("source_event_id", "TEXT"),
    ("source_url", "TEXT NOT NULL DEFAULT ''"),
    ("source_app", "TEXT NOT NULL DEFAULT ''"),
    ("confidence", "REAL NOT NULL DEFAULT 1.0"),
    ("superseded_by", "TEXT NOT NULL DEFAULT ''"),
    ("occurred_at", "TEXT NOT NULL DEFAULT ''"),
]

SCHEMA = """
PRAGMA journal_mode = WAL;

CREATE TABLE IF NOT EXISTS projects (
    id               TEXT PRIMARY KEY,
    name             TEXT NOT NULL UNIQUE COLLATE NOCASE,
    description      TEXT NOT NULL DEFAULT '',
    keywords         TEXT NOT NULL DEFAULT '',
    auto_capture     INTEGER NOT NULL DEFAULT 1,
    allowed_sources  TEXT NOT NULL DEFAULT '',
    created_at       TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS items (
    id              TEXT PRIMARY KEY,
    project_id      TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    kind            TEXT NOT NULL DEFAULT 'note',
    status          TEXT NOT NULL DEFAULT 'user_note',
    title           TEXT NOT NULL,
    body            TEXT NOT NULL,
    tags            TEXT NOT NULL DEFAULT '',
    source_event_id TEXT,
    source_url      TEXT NOT NULL DEFAULT '',
    source_app      TEXT NOT NULL DEFAULT '',
    confidence      REAL NOT NULL DEFAULT 1.0,
    superseded_by   TEXT NOT NULL DEFAULT '',
    occurred_at     TEXT NOT NULL DEFAULT '',
    created_at      TEXT NOT NULL,
    updated_at      TEXT NOT NULL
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

-- Stage 1 of memory: raw captured events with provenance. Never overwritten
-- when curated memory is derived from them.
CREATE TABLE IF NOT EXISTS capture_events (
    id                     TEXT PRIMARY KEY,
    source                 TEXT NOT NULL,
    source_kind            TEXT NOT NULL DEFAULT '',
    url                    TEXT NOT NULL DEFAULT '',
    title                  TEXT NOT NULL DEFAULT '',
    content                TEXT NOT NULL DEFAULT '',
    metadata               TEXT NOT NULL DEFAULT '{}',
    context                TEXT NOT NULL DEFAULT '{}',
    occurred_at            TEXT NOT NULL,
    captured_at            TEXT NOT NULL,
    requested_project_id   TEXT NOT NULL DEFAULT '',
    project_id             TEXT REFERENCES projects(id) ON DELETE SET NULL,
    status                 TEXT NOT NULL DEFAULT 'pending',
    relevance              REAL NOT NULL DEFAULT 0,
    confidence             REAL NOT NULL DEFAULT 0,
    classification_reason  TEXT NOT NULL DEFAULT '',
    fingerprint            TEXT NOT NULL UNIQUE,
    attempts               INTEGER NOT NULL DEFAULT 0,
    error                  TEXT NOT NULL DEFAULT '',
    processed_at           TEXT NOT NULL DEFAULT '',
    item_ids               TEXT NOT NULL DEFAULT '[]',
    corrected              INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS event_embeddings (
    event_id TEXT PRIMARY KEY REFERENCES capture_events(id) ON DELETE CASCADE,
    model    TEXT NOT NULL,
    dim      INTEGER NOT NULL,
    norm     REAL NOT NULL,
    vector   BLOB NOT NULL
);

-- Provenance links: one curated item can be corroborated by several events.
CREATE TABLE IF NOT EXISTS item_sources (
    id         TEXT PRIMARY KEY,
    item_id    TEXT NOT NULL REFERENCES items(id) ON DELETE CASCADE,
    event_id   TEXT REFERENCES capture_events(id) ON DELETE SET NULL,
    url        TEXT NOT NULL DEFAULT '',
    title      TEXT NOT NULL DEFAULT '',
    source_app TEXT NOT NULL DEFAULT '',
    captured_at TEXT NOT NULL,
    UNIQUE (item_id, event_id)
);

CREATE TABLE IF NOT EXISTS item_relations (
    id           TEXT PRIMARY KEY,
    from_item_id TEXT NOT NULL REFERENCES items(id) ON DELETE CASCADE,
    to_item_id   TEXT NOT NULL REFERENCES items(id) ON DELETE CASCADE,
    relation     TEXT NOT NULL,
    confidence   REAL NOT NULL DEFAULT 0,
    note         TEXT NOT NULL DEFAULT '',
    created_at   TEXT NOT NULL,
    UNIQUE (from_item_id, to_item_id, relation)
);

CREATE TABLE IF NOT EXISTS classification_feedback (
    id                  TEXT PRIMARY KEY,
    event_id            TEXT REFERENCES capture_events(id) ON DELETE SET NULL,
    text                TEXT NOT NULL,
    project_id          TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    previous_project_id TEXT NOT NULL DEFAULT '',
    created_at          TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS settings (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_items_project ON items(project_id);
CREATE INDEX IF NOT EXISTS idx_shares_to ON shares(to_project_id);
CREATE INDEX IF NOT EXISTS idx_events_status ON capture_events(status);
CREATE INDEX IF NOT EXISTS idx_events_project ON capture_events(project_id);
CREATE INDEX IF NOT EXISTS idx_events_captured ON capture_events(captured_at);
CREATE INDEX IF NOT EXISTS idx_sources_item ON item_sources(item_id);
CREATE INDEX IF NOT EXISTS idx_sources_event ON item_sources(event_id);
CREATE INDEX IF NOT EXISTS idx_relations_from ON item_relations(from_item_id);
CREATE INDEX IF NOT EXISTS idx_relations_to ON item_relations(to_item_id);
CREATE INDEX IF NOT EXISTS idx_feedback_project ON classification_feedback(project_id);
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


def _columns(con: sqlite3.Connection, table: str) -> set[str]:
    return {row[1] for row in con.execute(f"PRAGMA table_info({table})").fetchall()}


def migrate(con: sqlite3.Connection) -> list[str]:
    """Add columns introduced after v0.1 to an existing database. Returns added names."""
    added: list[str] = []
    for table, columns in (("projects", PROJECT_EXTRA_COLUMNS), ("items", ITEM_EXTRA_COLUMNS)):
        present = _columns(con, table)
        for name, ddl in columns:
            if name not in present:
                con.execute(f"ALTER TABLE {table} ADD COLUMN {name} {ddl}")
                added.append(f"{table}.{name}")
    if "items.status" in added:
        # Existing rows predate evidence statuses; derive a sensible default.
        con.execute(
            """UPDATE items SET status = CASE kind
                 WHEN 'decision' THEN 'confirmed_decision'
                 WHEN 'constraint' THEN 'constraint'
                 WHEN 'requirement' THEN 'requirement'
                 WHEN 'finding' THEN 'sourced_finding'
                 WHEN 'question' THEN 'unresolved_question'
                 WHEN 'implementation' THEN 'completed_implementation'
                 WHEN 'idea' THEN 'possible_idea'
                 WHEN 'activity' THEN 'activity'
                 ELSE 'user_note' END"""
        )
    # Indexes that depend on columns added above must be created after the ALTERs.
    con.execute("CREATE INDEX IF NOT EXISTS idx_items_status ON items(status)")
    con.execute("CREATE INDEX IF NOT EXISTS idx_items_source_event ON items(source_event_id)")
    return added


def init(path: str | os.PathLike | None = None) -> Path:
    """Create or migrate the schema and return the database path."""
    p = db_path(path)
    con = connect(p)
    try:
        con.executescript(SCHEMA)
        migrate(con)
        con.commit()
    finally:
        con.close()
    return p
