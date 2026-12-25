"""Optional S3 snapshot sync: carry ContextBridge memory between machines.

The local SQLite database stays the source of truth. Nothing here runs unless a
bucket is configured, so a machine with no AWS set up keeps the plain
local-only flow:

    CONTEXTBRIDGE_S3_BUCKET    bucket name; sync is off when unset
    CONTEXTBRIDGE_S3_PREFIX    key prefix inside the bucket (default "contextbridge")
    CONTEXTBRIDGE_S3_REGION    region (default "us-east-1")
    CONTEXTBRIDGE_S3_ENDPOINT  optional endpoint URL, for S3-compatible services
                               and for tests against a local stub
    CONTEXTBRIDGE_SYNC_DEVICE  label written into the manifest (default hostname)

Credentials come from the normal AWS chain (AWS_ACCESS_KEY_ID /
AWS_SECRET_ACCESS_KEY, ~/.aws/credentials, or an instance role). This module
never stores them and never prints them.

What travels: projects (including keywords, auto-capture policy and allowed
sources), curated items with provenance/status/confidence, explicit shares,
raw capture events, item sources, item relations, classification feedback and
preference settings. What never leaves the machine in a snapshot:

* the API token hash (``settings.api_token_hash``) - each device keeps its own
  token; environment tokens are never stored in the database at all;
* the local search log (``searches``) and embeddings/event_embeddings - vectors
  are recomputed on the machine that reads the snapshot, so a laptop using the
  60 MB model and a server on the lexical fallback stay in step.

The snapshot copy is sanitised with ``secure_delete`` and ``VACUUM`` before it
is hashed or uploaded, so deleted secrets do not linger in free pages.

Merge rules on pull (newer write wins per item/event; remote rows never delete
local rows):

* projects are matched by name, case-insensitively, so the same project created
  on two machines ends up as one (local project settings win);
* projects are added when missing;
* raw capture events are added by id; if the same fingerprint already exists
  under another id the remote id maps to the local one so provenance survives;
* an item that exists on both sides keeps whichever copy has the later
  ``updated_at`` (and its stored vector is dropped so it is re-embedded);
* shares, item sources, relations and feedback are added only when the item,
  event and project they reference exist after merging;
* preference settings are copied only for keys missing locally; ``api_token_hash``
  is never copied;
* nothing is deleted locally by a pull.
"""

from __future__ import annotations

import hashlib
import json
import os
import socket
import sqlite3
import tempfile
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from . import db as dbmod


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@dataclass
class SyncConfig:
    bucket: str
    prefix: str = "contextbridge"
    region: str = "us-east-1"
    endpoint: str | None = None
    device: str = ""

    @property
    def db_key(self) -> str:
        return f"{self.prefix.rstrip('/')}/contextbridge.db"

    @property
    def manifest_key(self) -> str:
        return f"{self.prefix.rstrip('/')}/manifest.json"

    @classmethod
    def from_env(cls, bucket: str | None = None, prefix: str | None = None) -> "SyncConfig | None":
        """Build a config from the environment, or None when sync is off."""
        bucket = (bucket or os.environ.get("CONTEXTBRIDGE_S3_BUCKET") or "").strip()
        if not bucket:
            return None
        return cls(
            bucket=bucket,
            prefix=(prefix or os.environ.get("CONTEXTBRIDGE_S3_PREFIX") or "contextbridge").strip(),
            region=(os.environ.get("CONTEXTBRIDGE_S3_REGION") or "us-east-1").strip(),
            endpoint=(os.environ.get("CONTEXTBRIDGE_S3_ENDPOINT") or "").strip() or None,
            device=(os.environ.get("CONTEXTBRIDGE_SYNC_DEVICE") or socket.gethostname()).strip(),
        )


# --------------------------------------------------------------------- client


def _client(cfg: SyncConfig):
    """A boto3 S3 client. Imported lazily so boto3 stays an optional extra."""
    import boto3
    from botocore.config import Config

    kwargs: dict = {"region_name": cfg.region}
    if cfg.endpoint:
        kwargs["endpoint_url"] = cfg.endpoint
        kwargs["config"] = Config(s3={"addressing_style": "path"})
    return boto3.client("s3", **kwargs)


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


# ------------------------------------------------------------------- snapshot


def snapshot(db_path: str | os.PathLike | None = None) -> Path:
    """A consistent copy of the live database, WAL included."""
    src = dbmod.db_path(db_path)
    if not src.exists():
        raise FileNotFoundError(f"no database at {src}")
    fd, tmp = tempfile.mkstemp(prefix="contextbridge-snapshot-", suffix=".db")
    os.close(fd)
    dest = Path(tmp)
    con = sqlite3.connect(str(src), timeout=15)
    try:
        out = sqlite3.connect(str(dest))
        try:
            con.backup(out)
            out.commit()
        finally:
            out.close()
    finally:
        con.close()
    return dest


def _sanitize(path: Path) -> None:
    """Remove local-only secrets/history and compact the snapshot file."""
    con = sqlite3.connect(str(path))
    try:
        con.execute("PRAGMA secure_delete = ON")
        con.execute("DELETE FROM settings WHERE key = 'api_token_hash'")
        for table in ("searches", "embeddings", "event_embeddings"):
            try:
                con.execute(f"DELETE FROM {table}")
            except sqlite3.OperationalError:
                pass  # older snapshot without that table
        con.commit()
        con.execute("VACUUM")
    finally:
        con.close()


_COUNT_KEYS = (
    "projects",
    "items",
    "shares",
    "capture_events",
    "item_sources",
    "item_relations",
    "classification_feedback",
)


def _counts(path: Path) -> dict:
    con = sqlite3.connect(str(path))
    try:
        out = {}
        for table in _COUNT_KEYS:
            try:
                out[table] = int(con.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])
            except sqlite3.OperationalError:
                out[table] = 0
        return out
    finally:
        con.close()


# ----------------------------------------------------------------------- push


def push(db_path: str | os.PathLike | None = None, cfg: SyncConfig | None = None) -> dict:
    """Upload a sanitised snapshot of the local database plus a manifest."""
    cfg = cfg or SyncConfig.from_env()
    if cfg is None:
        raise RuntimeError(
            "S3 sync is not configured: set CONTEXTBRIDGE_S3_BUCKET (and credentials) first"
        )
    snap = snapshot(db_path)
    try:
        _sanitize(snap)
        counts = _counts(snap)
        digest = _sha256(snap)
        size = snap.stat().st_size
        client = _client(cfg)
        with open(snap, "rb") as fh:
            client.put_object(
                Bucket=cfg.bucket,
                Key=cfg.db_key,
                Body=fh,
                ContentType="application/vnd.sqlite3",
            )
        manifest = {
            "pushed_at": _now(),
            "device": cfg.device,
            "key": cfg.db_key,
            "bytes": size,
            "sha256": digest,
            "counts": counts,
            "excludes": ["settings.api_token_hash", "searches", "embeddings", "event_embeddings"],
        }
        client.put_object(
            Bucket=cfg.bucket,
            Key=cfg.manifest_key,
            Body=json.dumps(manifest, indent=2).encode("utf-8"),
            ContentType="application/json",
        )
        return {
            "action": "push",
            "bucket": cfg.bucket,
            "key": cfg.db_key,
            "bytes": size,
            "sha256": digest,
            "counts": counts,
            "device": cfg.device,
        }
    finally:
        snap.unlink(missing_ok=True)


# ----------------------------------------------------------------------- pull


def _download(cfg: SyncConfig, dest: Path) -> dict:
    client = _client(cfg)
    obj = client.get_object(Bucket=cfg.bucket, Key=cfg.db_key)
    body = obj["Body"].read()
    dest.write_bytes(body)
    if not body.startswith(b"SQLite format 3\x00"):
        raise RuntimeError("remote snapshot is not a SQLite database")
    con = sqlite3.connect(str(dest))
    try:
        ok = con.execute("PRAGMA integrity_check").fetchone()[0]
    finally:
        con.close()
    if ok != "ok":
        raise RuntimeError(f"remote snapshot failed integrity_check: {ok}")
    try:
        manifest = json.loads(
            client.get_object(Bucket=cfg.bucket, Key=cfg.manifest_key)["Body"].read()
        )
    except Exception:  # manifest is informational; its absence is not fatal
        manifest = {}
    return {"bytes": len(body), "sha256": hashlib.sha256(body).hexdigest(), "manifest": manifest}


def _table_exists(con: sqlite3.Connection, schema: str, table: str) -> bool:
    row = con.execute(
        f"SELECT 1 FROM {schema}.sqlite_master WHERE type = 'table' AND name = ?", (table,)
    ).fetchone()
    return row is not None


def _remote_columns(con: sqlite3.Connection, table: str) -> set[str]:
    try:
        return {row[1] for row in con.execute(f"PRAGMA remote.table_info('{table}')")}
    except sqlite3.OperationalError:
        return set()


def merge(local_path: str | os.PathLike, remote_path: str | os.PathLike) -> dict:
    """Fold the remote snapshot into the local database. Local rows are kept."""
    con = sqlite3.connect(str(local_path), timeout=15)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    stats = {
        "projects_added": 0,
        "events_added": 0,
        "events_mapped": 0,
        "items_added": 0,
        "items_updated": 0,
        "shares_added": 0,
        "item_sources_added": 0,
        "relations_added": 0,
        "feedback_added": 0,
        "settings_added": 0,
    }
    try:
        con.execute("ATTACH DATABASE ? AS remote", (str(remote_path),))

        # --- projects: matched by name case-insensitively ------------------
        rmap: dict[str, str] = {}
        for rp in con.execute("SELECT * FROM remote.projects ORDER BY created_at ASC"):
            hit = con.execute(
                "SELECT id FROM projects WHERE name = ? COLLATE NOCASE", (rp["name"],)
            ).fetchone()
            if hit:
                rmap[rp["id"]] = hit["id"]
                continue
            con.execute(
                """INSERT INTO projects (id, name, description, keywords, auto_capture,
                                         allowed_sources, created_at)
                   VALUES (?,?,?,?,?,?,?)""",
                (
                    rp["id"],
                    rp["name"],
                    rp["description"] if "description" in rp.keys() else "",
                    rp["keywords"] if "keywords" in rp.keys() else "",
                    rp["auto_capture"] if "auto_capture" in rp.keys() else 1,
                    rp["allowed_sources"] if "allowed_sources" in rp.keys() else "",
                    rp["created_at"],
                ),
            )
            rmap[rp["id"]] = rp["id"]
            stats["projects_added"] += 1

        # --- raw capture events: added by id, fingerprint collisions mapped -
        emap: dict[str, str] = {}
        has_events = _table_exists(con, "remote", "capture_events")
        if has_events:
            for re_ in con.execute("SELECT * FROM remote.capture_events ORDER BY captured_at ASC"):
                keys = set(re_.keys())
                local = con.execute(
                    "SELECT id FROM capture_events WHERE id = ?", (re_["id"],)
                ).fetchone()
                if local:
                    emap[re_["id"]] = local["id"]
                    continue
                by_fp = con.execute(
                    "SELECT id FROM capture_events WHERE fingerprint = ?", (re_["fingerprint"],)
                ).fetchone()
                if by_fp:
                    emap[re_["id"]] = by_fp["id"]
                    stats["events_mapped"] += 1
                    continue
                pid = rmap.get(re_["project_id"]) if re_["project_id"] else None
                requested_id = re_["requested_project_id"] if "requested_project_id" in keys else ""
                requested_id = rmap.get(requested_id, requested_id) if requested_id else ""
                con.execute(
                    """INSERT INTO capture_events
                       (id, source, source_kind, url, title, content, metadata, context,
                        occurred_at, captured_at, requested_project_id, project_id, status,
                        relevance, confidence, classification_reason, fingerprint, attempts,
                        error, processed_at, item_ids, corrected)
                       VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (
                        re_["id"],
                        re_["source"],
                        re_["source_kind"] if "source_kind" in keys else "",
                        re_["url"] if "url" in keys else "",
                        re_["title"] if "title" in keys else "",
                        re_["content"] if "content" in keys else "",
                        re_["metadata"] if "metadata" in keys else "{}",
                        re_["context"] if "context" in keys else "{}",
                        re_["occurred_at"],
                        re_["captured_at"],
                        requested_id,
                        pid,
                        re_["status"] if "status" in keys else "processed",
                        re_["relevance"] if "relevance" in keys else 0.0,
                        re_["confidence"] if "confidence" in keys else 0.0,
                        re_["classification_reason"] if "classification_reason" in keys else "",
                        re_["fingerprint"],
                        re_["attempts"] if "attempts" in keys else 0,
                        re_["error"] if "error" in keys else "",
                        re_["processed_at"] if "processed_at" in keys else "",
                        re_["item_ids"] if "item_ids" in keys else "[]",
                        re_["corrected"] if "corrected" in keys else 0,
                    ),
                )
                emap[re_["id"]] = re_["id"]
                stats["events_added"] += 1

        # --- curated items --------------------------------------------------
        for ri in con.execute("SELECT * FROM remote.items ORDER BY created_at ASC"):
            keys = set(ri.keys())
            pid = rmap.get(ri["project_id"], ri["project_id"])
            source_event_id = ri["source_event_id"] if "source_event_id" in keys else None
            if source_event_id:
                source_event_id = emap.get(source_event_id, source_event_id)
            local = con.execute(
                "SELECT id, updated_at FROM items WHERE id = ?", (ri["id"],)
            ).fetchone()
            if local is None:
                con.execute(
                    """INSERT INTO items
                       (id, project_id, kind, status, title, body, tags, source_event_id,
                        source_url, source_app, confidence, superseded_by, occurred_at,
                        created_at, updated_at)
                       VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (
                        ri["id"],
                        pid,
                        ri["kind"],
                        ri["status"] if "status" in keys else "user_note",
                        ri["title"],
                        ri["body"],
                        ri["tags"],
                        source_event_id,
                        ri["source_url"] if "source_url" in keys else "",
                        ri["source_app"] if "source_app" in keys else "",
                        ri["confidence"] if "confidence" in keys else 1.0,
                        ri["superseded_by"] if "superseded_by" in keys else "",
                        ri["occurred_at"] if "occurred_at" in keys else "",
                        ri["created_at"],
                        ri["updated_at"],
                    ),
                )
                stats["items_added"] += 1
            elif (ri["updated_at"] or "") > (local["updated_at"] or ""):
                con.execute(
                    """UPDATE items SET project_id = ?, kind = ?, status = ?, title = ?, body = ?,
                              tags = ?, source_event_id = ?, source_url = ?, source_app = ?,
                              confidence = ?, superseded_by = ?, occurred_at = ?, updated_at = ?
                       WHERE id = ?""",
                    (
                        pid,
                        ri["kind"],
                        ri["status"] if "status" in keys else "user_note",
                        ri["title"],
                        ri["body"],
                        ri["tags"],
                        source_event_id,
                        ri["source_url"] if "source_url" in keys else "",
                        ri["source_app"] if "source_app" in keys else "",
                        ri["confidence"] if "confidence" in keys else 1.0,
                        ri["superseded_by"] if "superseded_by" in keys else "",
                        ri["occurred_at"] if "occurred_at" in keys else "",
                        ri["updated_at"],
                        ri["id"],
                    ),
                )
                # The text changed, so the stored vector is stale.
                con.execute("DELETE FROM embeddings WHERE item_id = ?", (ri["id"],))
                stats["items_updated"] += 1

        # --- shares ---------------------------------------------------------
        for rs in con.execute("SELECT * FROM remote.shares ORDER BY created_at ASC"):
            if not con.execute("SELECT 1 FROM items WHERE id = ?", (rs["item_id"],)).fetchone():
                continue
            cur = con.execute(
                """INSERT OR IGNORE INTO shares
                   (id, item_id, from_project_id, to_project_id, note, created_at)
                   VALUES (?,?,?,?,?,?)""",
                (
                    rs["id"],
                    rs["item_id"],
                    rmap.get(rs["from_project_id"], rs["from_project_id"]),
                    rmap.get(rs["to_project_id"], rs["to_project_id"]),
                    rs["note"],
                    rs["created_at"],
                ),
            )
            if cur.rowcount:
                stats["shares_added"] += 1

        # --- provenance links ----------------------------------------------
        if _table_exists(con, "remote", "item_sources"):
            for rsrc in con.execute("SELECT * FROM remote.item_sources ORDER BY captured_at ASC"):
                if not con.execute("SELECT 1 FROM items WHERE id = ?", (rsrc["item_id"],)).fetchone():
                    continue
                event_id = rsrc["event_id"]
                if event_id:
                    event_id = emap.get(event_id)
                    if event_id is None:
                        continue
                cur = con.execute(
                    """INSERT OR IGNORE INTO item_sources
                       (id, item_id, event_id, url, title, source_app, captured_at)
                       VALUES (?,?,?,?,?,?,?)""",
                    (
                        rsrc["id"],
                        rsrc["item_id"],
                        event_id,
                        rsrc["url"],
                        rsrc["title"],
                        rsrc["source_app"],
                        rsrc["captured_at"],
                    ),
                )
                if cur.rowcount:
                    stats["item_sources_added"] += 1

        # --- relations ------------------------------------------------------
        if _table_exists(con, "remote", "item_relations"):
            for rr in con.execute("SELECT * FROM remote.item_relations ORDER BY created_at ASC"):
                present = con.execute(
                    "SELECT COUNT(*) FROM items WHERE id IN (?, ?)",
                    (rr["from_item_id"], rr["to_item_id"]),
                ).fetchone()[0]
                if present < 2 or rr["from_item_id"] == rr["to_item_id"]:
                    continue
                cur = con.execute(
                    """INSERT OR IGNORE INTO item_relations
                       (id, from_item_id, to_item_id, relation, confidence, note, created_at)
                       VALUES (?,?,?,?,?,?,?)""",
                    (
                        rr["id"],
                        rr["from_item_id"],
                        rr["to_item_id"],
                        rr["relation"],
                        rr["confidence"],
                        rr["note"],
                        rr["created_at"],
                    ),
                )
                if cur.rowcount:
                    stats["relations_added"] += 1

        # --- classification feedback ---------------------------------------
        if _table_exists(con, "remote", "classification_feedback"):
            for rf in con.execute("SELECT * FROM remote.classification_feedback ORDER BY created_at ASC"):
                pid = rmap.get(rf["project_id"])
                if not pid:
                    continue
                event_id = rf["event_id"]
                if event_id:
                    event_id = emap.get(event_id)
                    if event_id is None:
                        continue
                cur = con.execute(
                    """INSERT OR IGNORE INTO classification_feedback
                       (id, event_id, text, project_id, previous_project_id, created_at)
                       VALUES (?,?,?,?,?,?)""",
                    (
                        rf["id"],
                        event_id,
                        rf["text"],
                        pid,
                        rmap.get(rf["previous_project_id"], rf["previous_project_id"] or ""),
                        rf["created_at"],
                    ),
                )
                if cur.rowcount:
                    stats["feedback_added"] += 1

        # --- settings: fill missing keys only, never the API token hash -----
        if _table_exists(con, "remote", "settings"):
            cur = con.execute(
                """INSERT OR IGNORE INTO settings (key, value)
                   SELECT key, value FROM remote.settings
                   WHERE key != 'api_token_hash'"""
            )
            stats["settings_added"] = max(0, cur.rowcount)

        con.commit()
        con.execute("DETACH DATABASE remote")
        return stats
    finally:
        con.close()


def pull(db_path: str | os.PathLike | None = None, cfg: SyncConfig | None = None) -> dict:
    """Download the remote snapshot and merge it into the local database.

    Newly added or changed items have no local vector yet; run
    ``Store(db_path).ensure_index()`` afterwards (the CLI ``sync`` command does
    this automatically) to make them searchable semantically.
    """
    cfg = cfg or SyncConfig.from_env()
    if cfg is None:
        raise RuntimeError(
            "S3 sync is not configured: set CONTEXTBRIDGE_S3_BUCKET (and credentials) first"
        )
    local = dbmod.init(db_path)  # create the schema on a fresh machine
    fd, tmp = tempfile.mkstemp(prefix="contextbridge-remote-", suffix=".db")
    os.close(fd)
    remote = Path(tmp)
    try:
        got = _download(cfg, remote)
        before = _counts(local)
        stats = merge(local, remote)
        after = _counts(local)
        return {
            "action": "pull",
            "bucket": cfg.bucket,
            "key": cfg.db_key,
            "remote_bytes": got["bytes"],
            "remote_sha256": got["sha256"],
            "remote_manifest": got["manifest"],
            "local_before": before,
            "local_after": after,
            "reindex_needed": bool(stats["items_added"] or stats["items_updated"]),
            **stats,
        }
    finally:
        remote.unlink(missing_ok=True)


def sync(db_path: str | os.PathLike | None = None, cfg: SyncConfig | None = None) -> dict:
    """Pull, then push the merged result so both machines converge."""
    pulled = pull(db_path, cfg)
    pushed = push(db_path, cfg)
    return {"action": "sync", "pull": pulled, "push": pushed}


def status(cfg: SyncConfig | None = None) -> dict:
    """Report whether sync is configured and what the bucket currently holds."""
    cfg = cfg or SyncConfig.from_env()
    if cfg is None:
        return {
            "enabled": False,
            "hint": "set CONTEXTBRIDGE_S3_BUCKET to turn sync on; local-only mode is unchanged",
        }
    out = {
        "enabled": True,
        "bucket": cfg.bucket,
        "prefix": cfg.prefix,
        "region": cfg.region,
        "endpoint": cfg.endpoint,
        "device": cfg.device,
    }
    try:
        client = _client(cfg)
        head = client.head_object(Bucket=cfg.bucket, Key=cfg.db_key)
        out["remote"] = {"bytes": head["ContentLength"], "last_modified": str(head["LastModified"])}
        try:
            out["manifest"] = json.loads(
                client.get_object(Bucket=cfg.bucket, Key=cfg.manifest_key)["Body"].read()
            )
        except Exception:
            out["manifest"] = None
    except Exception as exc:  # report, do not crash a status call
        out["remote_error"] = f"{type(exc).__name__}: {exc}"
    return out
