"""Optional S3 sync: carry one project memory between machines.

The local SQLite file stays the source of truth. Nothing here runs unless a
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

What travels: projects, items, shares. What stays local: the search log
(``searches``) and the embeddings table, because vectors are recomputed on the
machine that reads them - that keeps a laptop with the 60 MB model and a
machine on the lexical fallback in step.

Merge rules on pull (last write wins per row, nothing is deleted):

* projects are matched by name, case-insensitively, so the same project
  created on two machines ends up as one;
* an item that exists on both sides keeps whichever copy has the later
  ``updated_at``;
* a share is added when its item and target project exist;
* remote rows never delete local rows.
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

    kwargs = {"region_name": cfg.region}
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


def _counts(path: Path) -> dict:
    con = sqlite3.connect(str(path))
    try:
        def one(sql: str) -> int:
            return int(con.execute(sql).fetchone()[0])

        return {
            "projects": one("SELECT COUNT(*) FROM projects"),
            "items": one("SELECT COUNT(*) FROM items"),
            "shares": one("SELECT COUNT(*) FROM shares"),
        }
    finally:
        con.close()


# ----------------------------------------------------------------------- push


def push(db_path: str | os.PathLike | None = None, cfg: SyncConfig | None = None) -> dict:
    """Upload a snapshot of the local database plus a manifest."""
    cfg = cfg or SyncConfig.from_env()
    if cfg is None:
        raise RuntimeError(
            "S3 sync is not configured: set CONTEXTBRIDGE_S3_BUCKET (and credentials) first"
        )
    snap = snapshot(db_path)
    try:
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


def merge(local_path: str | os.PathLike, remote_path: str | os.PathLike) -> dict:
    """Fold the remote snapshot into the local database. Local rows are kept."""
    con = sqlite3.connect(str(local_path), timeout=15)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    stats = {"projects_added": 0, "items_added": 0, "items_updated": 0, "shares_added": 0}
    try:
        con.execute("ATTACH DATABASE ? AS remote", (str(remote_path),))

        rmap: dict[str, str] = {}
        for rp in con.execute("SELECT id, name, description, created_at FROM remote.projects"):
            hit = con.execute(
                "SELECT id FROM projects WHERE name = ? COLLATE NOCASE", (rp["name"],)
            ).fetchone()
            if hit:
                rmap[rp["id"]] = hit["id"]
                continue
            con.execute(
                "INSERT INTO projects (id, name, description, created_at) VALUES (?,?,?,?)",
                (rp["id"], rp["name"], rp["description"], rp["created_at"]),
            )
            rmap[rp["id"]] = rp["id"]
            stats["projects_added"] += 1

        for ri in con.execute(
            "SELECT id, project_id, kind, title, body, tags, created_at, updated_at FROM remote.items"
        ):
            pid = rmap.get(ri["project_id"], ri["project_id"])
            local = con.execute(
                "SELECT id, updated_at FROM items WHERE id = ?", (ri["id"],)
            ).fetchone()
            if local is None:
                con.execute(
                    """INSERT INTO items (id, project_id, kind, title, body, tags, created_at, updated_at)
                       VALUES (?,?,?,?,?,?,?,?)""",
                    (
                        ri["id"], pid, ri["kind"], ri["title"], ri["body"],
                        ri["tags"], ri["created_at"], ri["updated_at"],
                    ),
                )
                stats["items_added"] += 1
            elif (ri["updated_at"] or "") > (local["updated_at"] or ""):
                con.execute(
                    """UPDATE items SET project_id = ?, kind = ?, title = ?, body = ?,
                              tags = ?, updated_at = ? WHERE id = ?""",
                    (
                        pid, ri["kind"], ri["title"], ri["body"], ri["tags"],
                        ri["updated_at"], ri["id"],
                    ),
                )
                # the text changed, so the stored vector is stale
                con.execute("DELETE FROM embeddings WHERE item_id = ?", (ri["id"],))
                stats["items_updated"] += 1

        for rs in con.execute(
            "SELECT id, item_id, from_project_id, to_project_id, note, created_at FROM remote.shares"
        ):
            if not con.execute("SELECT 1 FROM items WHERE id = ?", (rs["item_id"],)).fetchone():
                continue
            cur = con.execute(
                """INSERT OR IGNORE INTO shares (id, item_id, from_project_id, to_project_id, note, created_at)
                   VALUES (?,?,?,?,?,?)""",
                (
                    rs["id"], rs["item_id"],
                    rmap.get(rs["from_project_id"], rs["from_project_id"]),
                    rmap.get(rs["to_project_id"], rs["to_project_id"]),
                    rs["note"], rs["created_at"],
                ),
            )
            if cur.rowcount:
                stats["shares_added"] += 1

        con.commit()
        con.execute("DETACH DATABASE remote")
        return stats
    finally:
        con.close()


def pull(db_path: str | os.PathLike | None = None, cfg: SyncConfig | None = None) -> dict:
    """Download the remote snapshot and merge it into the local database."""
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
