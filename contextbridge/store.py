"""ContextBridge core: projects, items, project-scoped search, explicit shares.

The isolation rule lives here, in SQL. A search inside project P builds its
candidate set with a WHERE clause (own items, or items explicitly shared into
P). Nothing outside that set is ever scored, so there is no post-filtering
step that could leak another project's text.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import math
import os
import re
import secrets
from array import array
from collections import Counter
from datetime import datetime, timezone
from typing import Any, Iterable

from . import db as dbmod
from .embeddings import load_embedder
from .memory_types import (
    KIND_DEFAULT_STATUS,
    STATUS_LABELS,
    STATUS_PRIORITY,
    is_authoritative,
    normalize_kind,
    normalize_status,
    status_rank,
)
from .privacy import normalize_domain
from .textutil import clamp, tokens
from .vectors import pack_vector, unpack_vector

MIN_SCORE = 0.05

DEFAULT_SETTINGS: dict[str, Any] = {
    "capture_paused": False,
    "sources": {"web": True, "youtube": True, "ai_chat": True, "manual": True},
    "excluded_domains": [],
    "redact_secrets": True,
    "auto_assign_threshold": 0.34,
    "auto_assign_margin": 0.06,
    "relevance_threshold": 0.33,
}

VALID_SOURCES = ("web", "youtube", "ai_chat", "manual")
_SOURCE_ALIASES = {
    "ai": "ai_chat",
    "chat": "ai_chat",
    "ai_chat": "ai_chat",
    "conversation": "ai_chat",
    "webpage": "web",
    "web_page": "web",
    "browser": "web",
    "video": "youtube",
    "youtube_video": "youtube",
    "note": "manual",
    "notes": "manual",
}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _new_id(prefix: str) -> str:
    return f"{prefix}_{secrets.token_hex(6)}"


# Compatibility aliases (older code/tests imported these helpers).
_pack = pack_vector
_unpack = unpack_vector


def _tags_to_list(tags: Any) -> list[str]:
    if tags is None:
        return []
    if isinstance(tags, str):
        raw = tags.split(",")
    else:
        raw = list(tags)
    out: list[str] = []
    for tag in raw:
        value = str(tag).strip()
        if value and value not in out:
            out.append(value)
    return out


def _normalize_keywords(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        raw = re.split(r"[,\n]", value)
    elif isinstance(value, (list, tuple, set)):
        raw = list(value)
    else:
        raw = [value]
    out: list[str] = []
    for item in raw:
        for part in str(item).split(","):
            word = part.strip()
            if word and word.lower() not in {o.lower() for o in out}:
                out.append(word)
    return ",".join(out)


def _normalize_allowed_sources(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        raw = re.split(r"[,\s]+", value)
    elif isinstance(value, (list, tuple, set)):
        raw = list(value)
    else:
        raw = [value]
    out: list[str] = []
    for item in raw:
        word = str(item).strip().lower()
        if not word:
            continue
        if word in ("all", "*"):
            return ""
        word = _SOURCE_ALIASES.get(word, word)
        if word not in VALID_SOURCES:
            raise ValueError(
                f"unknown source {item!r}; valid sources are: {', '.join(VALID_SOURCES)}"
            )
        if word not in out:
            out.append(word)
    return ",".join(out)


def _parse_project_row(row) -> dict:
    out = dict(row)
    keywords_raw = out.get("keywords") or ""
    allowed_raw = out.get("allowed_sources") or ""
    out["keywords"] = [k.strip() for k in str(keywords_raw).split(",") if k.strip()]
    out["allowed_sources"] = [s.strip() for s in str(allowed_raw).split(",") if s.strip()]
    out["auto_capture"] = bool(int(out.get("auto_capture") if out.get("auto_capture") is not None else 1))
    return out


class Store:
    """All reads and writes go through one store bound to one database file."""

    def __init__(self, path=None, embedder=None) -> None:
        self.path = dbmod.init(path)
        self.embedder = embedder or load_embedder()
        self.ensure_index()

    # ---------------------------------------------------------------- helpers

    def _con(self):
        return dbmod.connect(self.path)

    def _row_to_item(self, row) -> dict:
        keys = row.keys()
        tags_raw = row["tags"] if "tags" in keys else ""
        return {
            "id": row["id"],
            "project_id": row["project_id"],
            "project": row["project_name"] if "project_name" in keys else None,
            "kind": row["kind"],
            "status": row["status"] if "status" in keys else KIND_DEFAULT_STATUS.get(row["kind"], "user_note"),
            "title": row["title"],
            "body": row["body"],
            "tags": [t for t in (tags_raw or "").split(",") if t],
            "source_event_id": row["source_event_id"] if "source_event_id" in keys else None,
            "source_url": (row["source_url"] if "source_url" in keys else "") or "",
            "source_app": (row["source_app"] if "source_app" in keys else "") or "",
            "confidence": float(row["confidence"]) if "confidence" in keys and row["confidence"] is not None else 1.0,
            "superseded_by": (row["superseded_by"] if "superseded_by" in keys else "") or "",
            "occurred_at": (row["occurred_at"] if "occurred_at" in keys else "") or "",
            "created_at": row["created_at"],
            "updated_at": (row["updated_at"] if "updated_at" in keys else row["created_at"]) or row["created_at"],
        }

    # --------------------------------------------------------------- settings

    def get_settings(self) -> dict:
        settings = json.loads(json.dumps(DEFAULT_SETTINGS))
        con = self._con()
        try:
            rows = con.execute("SELECT key, value FROM settings").fetchall()
        finally:
            con.close()
        for row in rows:
            key = row["key"]
            if key == "api_token_hash":
                continue
            if key not in DEFAULT_SETTINGS:
                continue
            try:
                value = json.loads(row["value"])
            except (TypeError, json.JSONDecodeError):
                continue
            if key == "sources" and isinstance(value, dict):
                merged = dict(DEFAULT_SETTINGS["sources"])
                for source, enabled in value.items():
                    if source in merged:
                        merged[source] = bool(enabled)
                settings["sources"] = merged
            else:
                settings[key] = value
        return settings

    def _write_setting(self, key: str, value: Any) -> None:
        con = self._con()
        try:
            con.execute(
                """INSERT INTO settings (key, value) VALUES (?, ?)
                   ON CONFLICT(key) DO UPDATE SET value = excluded.value""",
                (key, json.dumps(value, ensure_ascii=False)),
            )
            con.commit()
        finally:
            con.close()

    def update_settings(self, patch: dict) -> dict:
        """Validate and persist a partial settings update. Returns all settings."""
        if not isinstance(patch, dict):
            raise ValueError("settings patch must be an object")
        current = self.get_settings()
        cleaned: dict[str, Any] = {}
        for key, value in patch.items():
            if key not in DEFAULT_SETTINGS:
                raise ValueError(f"unknown setting {key!r}")
            if key in ("capture_paused", "redact_secrets"):
                if not isinstance(value, bool):
                    raise ValueError(f"{key} must be true or false")
                cleaned[key] = value
            elif key == "sources":
                if not isinstance(value, dict):
                    raise ValueError("sources must be an object of source -> true/false")
                merged = dict(current["sources"])
                for source, enabled in value.items():
                    name = _SOURCE_ALIASES.get(str(source).strip().lower(), str(source).strip().lower())
                    if name not in VALID_SOURCES:
                        raise ValueError(f"unknown source {source!r}")
                    if not isinstance(enabled, bool):
                        raise ValueError(f"source switch for {name!r} must be true or false")
                    merged[name] = enabled
                cleaned[key] = merged
            elif key == "excluded_domains":
                if not isinstance(value, (list, tuple)):
                    raise ValueError("excluded_domains must be a list of domains")
                domains: list[str] = []
                for item in value:
                    host = normalize_domain(str(item))
                    if not host or any(ch in host for ch in " /\\"):
                        raise ValueError(f"invalid domain {item!r}")
                    if host not in domains:
                        domains.append(host)
                cleaned[key] = domains
            elif key in ("auto_assign_threshold", "auto_assign_margin", "relevance_threshold"):
                try:
                    number = float(value)
                except (TypeError, ValueError):
                    raise ValueError(f"{key} must be a number between 0 and 1") from None
                if not (0.0 <= number <= 1.0):
                    raise ValueError(f"{key} must be between 0 and 1")
                cleaned[key] = round(number, 4)
            else:
                cleaned[key] = value
        for key, value in cleaned.items():
            self._write_setting(key, value)
        return self.get_settings()

    def reset_settings(self) -> dict:
        con = self._con()
        try:
            for key in DEFAULT_SETTINGS:
                con.execute("DELETE FROM settings WHERE key = ?", (key,))
            con.commit()
        finally:
            con.close()
        return self.get_settings()

    # ------------------------------------------------------------- API tokens

    def _token_hash(self, token: str) -> str:
        return hashlib.sha256(str(token).encode("utf-8")).hexdigest()

    def set_api_token(self, token: str) -> None:
        token = str(token or "").strip()
        if len(token) < 8:
            raise ValueError("API token must be at least 8 characters")
        self._write_setting("api_token_hash", self._token_hash(token))

    def rotate_api_token(self) -> str:
        token = "cbt_" + secrets.token_urlsafe(24)
        self._write_setting("api_token_hash", self._token_hash(token))
        return token

    def clear_api_token(self) -> None:
        con = self._con()
        try:
            con.execute("DELETE FROM settings WHERE key = 'api_token_hash'")
            con.commit()
        finally:
            con.close()

    def has_api_token(self) -> bool:
        if os.environ.get("CONTEXTBRIDGE_API_TOKEN"):
            return True
        con = self._con()
        try:
            row = con.execute("SELECT value FROM settings WHERE key = 'api_token_hash'").fetchone()
            return bool(row and row["value"])
        finally:
            con.close()

    def verify_api_token(self, token: str | None) -> bool:
        """Check a presented token against CONTEXTBRIDGE_API_TOKEN or the stored hash."""
        env = os.environ.get("CONTEXTBRIDGE_API_TOKEN")
        presented = str(token or "")
        if env:
            return hmac.compare_digest(presented, env)
        con = self._con()
        try:
            row = con.execute("SELECT value FROM settings WHERE key = 'api_token_hash'").fetchone()
        finally:
            con.close()
        if not row or not row["value"]:
            return False
        try:
            stored = json.loads(row["value"])
        except (TypeError, json.JSONDecodeError):
            stored = row["value"]
        return hmac.compare_digest(self._token_hash(presented), str(stored))

    # --------------------------------------------------------------- projects

    def list_projects(self) -> list[dict]:
        con = self._con()
        try:
            rows = con.execute(
                """
                SELECT p.*,
                       (SELECT COUNT(*) FROM items i WHERE i.project_id = p.id AND i.superseded_by = '') AS item_count,
                       (SELECT COUNT(*) FROM items i WHERE i.project_id = p.id AND i.superseded_by != '') AS superseded_count,
                       (SELECT COUNT(*) FROM items i WHERE i.project_id = p.id) AS item_count_total,
                       (SELECT COUNT(*) FROM shares s WHERE s.to_project_id = p.id) AS shared_in,
                       (SELECT COUNT(*) FROM shares s WHERE s.from_project_id = p.id) AS shared_out
                FROM projects p
                ORDER BY p.created_at ASC, p.name COLLATE NOCASE ASC
                """
            ).fetchall()
            return [_parse_project_row(r) for r in rows]
        finally:
            con.close()

    def get_project(self, name_or_id: str) -> dict | None:
        con = self._con()
        try:
            row = con.execute(
                "SELECT * FROM projects WHERE id = ? OR name = ? COLLATE NOCASE",
                (name_or_id, name_or_id),
            ).fetchone()
            return _parse_project_row(row) if row else None
        finally:
            con.close()

    def create_project(
        self,
        name: str,
        description: str = "",
        keywords: Any = None,
        auto_capture: bool = True,
        allowed_sources: Any = None,
    ) -> dict:
        name = (name or "").strip()
        if not name:
            raise ValueError("project name is required")
        if len(name) > 120:
            raise ValueError("project name is too long (max 120 characters)")
        con = self._con()
        try:
            pid = _new_id("prj")
            now = _now()
            try:
                con.execute(
                    """INSERT INTO projects
                       (id, name, description, keywords, auto_capture, allowed_sources, created_at)
                       VALUES (?,?,?,?,?,?,?)""",
                    (
                        pid,
                        name,
                        (description or "").strip(),
                        _normalize_keywords(keywords),
                        int(bool(auto_capture)),
                        _normalize_allowed_sources(allowed_sources),
                        now,
                    ),
                )
            except Exception as exc:  # sqlite3.IntegrityError on the unique name
                if "UNIQUE" in str(exc):
                    raise ValueError(f"project {name!r} already exists") from exc
                raise
            con.commit()
        finally:
            con.close()
        return self.get_project(pid)  # type: ignore[return-value]

    def require_project(self, name_or_id: str) -> dict:
        project = self.get_project(name_or_id)
        if not project:
            known = ", ".join(p["name"] for p in self.list_projects()) or "(none yet)"
            raise ValueError(f"unknown project {name_or_id!r}. Existing projects: {known}")
        return project

    def update_project(self, name_or_id: str, **fields) -> dict:
        allowed = {"name", "description", "keywords", "auto_capture", "allowed_sources"}
        unknown = set(fields) - allowed
        if unknown:
            raise ValueError(f"cannot update project field(s): {', '.join(sorted(unknown))}")
        project = self.require_project(name_or_id)
        sets: list[str] = []
        args: list[Any] = []
        for key, value in fields.items():
            if key == "name":
                new_name = (value or "").strip()
                if not new_name:
                    raise ValueError("project name cannot be empty")
                if len(new_name) > 120:
                    raise ValueError("project name is too long (max 120 characters)")
                sets.append("name = ?")
                args.append(new_name)
            elif key == "description":
                sets.append("description = ?")
                args.append((value or "").strip())
            elif key == "keywords":
                sets.append("keywords = ?")
                args.append(_normalize_keywords(value))
            elif key == "auto_capture":
                sets.append("auto_capture = ?")
                args.append(int(bool(value)))
            elif key == "allowed_sources":
                sets.append("allowed_sources = ?")
                args.append(_normalize_allowed_sources(value))
        if not sets:
            return project
        args.append(project["id"])
        con = self._con()
        try:
            try:
                con.execute(f"UPDATE projects SET {', '.join(sets)} WHERE id = ?", args)
            except Exception as exc:
                if "UNIQUE" in str(exc):
                    raise ValueError(f"project {fields.get('name')!r} already exists") from exc
                raise
            con.commit()
        finally:
            con.close()
        return self.require_project(project["id"])

    def delete_project(self, name_or_id: str) -> dict:
        project = self.require_project(name_or_id)
        con = self._con()
        try:
            items_deleted = con.execute(
                "SELECT COUNT(*) FROM items WHERE project_id = ?", (project["id"],)
            ).fetchone()[0]
            events_deleted = con.execute(
                "SELECT COUNT(*) FROM capture_events WHERE project_id = ? OR requested_project_id = ?",
                (project["id"], project["id"]),
            ).fetchone()[0]
            con.execute(
                "DELETE FROM capture_events WHERE project_id = ? OR requested_project_id = ?",
                (project["id"], project["id"]),
            )
            con.execute("DELETE FROM projects WHERE id = ?", (project["id"],))
            con.commit()
        finally:
            con.close()
        return {
            "deleted": True,
            "id": project["id"],
            "project": project["name"],
            "items_deleted": int(items_deleted),
            "events_deleted": int(events_deleted),
        }

    # ------------------------------------------------------------------ items

    def save_item(
        self,
        project: str,
        title: str,
        body: str,
        kind: str = "note",
        tags: Iterable[str] | str | None = None,
        status: str | None = None,
        source_event_id: str | None = None,
        source_url: str = "",
        source_app: str = "",
        confidence: float = 1.0,
        occurred_at: str = "",
        created_at: str | None = None,
    ) -> dict:
        proj = self.require_project(project)
        title = (title or "").strip()
        body = (body or "").strip()
        if not title:
            raise ValueError("title is required")
        if not body:
            raise ValueError("body is required")
        tag_list = _tags_to_list(tags)
        kind = normalize_kind(kind)
        status = normalize_status(status, kind)
        try:
            conf = clamp(float(confidence))
        except (TypeError, ValueError):
            conf = 1.0

        vec = self.embedder.embed([f"{title}\n{body}"])[0]
        blob, norm = pack_vector(vec)

        con = self._con()
        try:
            iid = _new_id("itm")
            now = _now()
            created = created_at or now
            con.execute(
                """INSERT INTO items
                   (id, project_id, kind, status, title, body, tags, source_event_id, source_url,
                    source_app, confidence, superseded_by, occurred_at, created_at, updated_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    iid,
                    proj["id"],
                    kind,
                    status,
                    title,
                    body,
                    ",".join(tag_list),
                    source_event_id or None,
                    (source_url or "").strip(),
                    (source_app or "").strip(),
                    conf,
                    "",
                    occurred_at or now,
                    created,
                    now,
                ),
            )
            con.execute(
                "INSERT INTO embeddings (item_id, model, dim, norm, vector) VALUES (?,?,?,?,?)",
                (iid, self.embedder.name, len(vec), norm, blob),
            )
            con.commit()
        finally:
            con.close()
        return self.require_item(iid)

    def get_item(self, item_id: str) -> dict | None:
        con = self._con()
        try:
            row = con.execute(
                """SELECT i.*, p.name AS project_name FROM items i
                   JOIN projects p ON p.id = i.project_id WHERE i.id = ?""",
                (item_id,),
            ).fetchone()
            return self._row_to_item(row) if row else None
        finally:
            con.close()

    def require_item(self, item_id: str) -> dict:
        item = self.get_item(item_id)
        if not item:
            raise ValueError(f"unknown item {item_id!r}")
        return item

    def update_item(self, item_id: str, **fields) -> dict | None:
        allowed = {
            "title", "body", "kind", "status", "tags", "source_url", "source_app",
            "confidence", "superseded_by", "occurred_at",
        }
        unknown = set(fields) - allowed
        if unknown:
            raise ValueError(f"cannot update item field(s): {', '.join(sorted(unknown))}")
        existing = self.get_item(item_id)
        if not existing:
            return None
        sets: list[str] = []
        args: list[Any] = []
        new_kind = existing["kind"]
        new_title = existing["title"]
        new_body = existing["body"]
        reindex = False
        for key, value in fields.items():
            if key == "title":
                value = (value or "").strip()
                if not value:
                    raise ValueError("title cannot be empty")
                new_title = value
                reindex = True
                sets.append("title = ?")
                args.append(value)
            elif key == "body":
                value = (value or "").strip()
                if not value:
                    raise ValueError("body cannot be empty")
                new_body = value
                reindex = True
                sets.append("body = ?")
                args.append(value)
            elif key == "kind":
                new_kind = normalize_kind(value)
                sets.append("kind = ?")
                args.append(new_kind)
            elif key == "status":
                new_status = normalize_status(value, new_kind)
                sets.append("status = ?")
                args.append(new_status)
            elif key == "tags":
                sets.append("tags = ?")
                args.append(",".join(_tags_to_list(value)))
            elif key in ("source_url", "source_app"):
                sets.append(f"{key} = ?")
                args.append((value or "").strip())
            elif key == "confidence":
                sets.append("confidence = ?")
                args.append(clamp(float(value)))
            elif key == "superseded_by":
                sets.append("superseded_by = ?")
                args.append((value or "").strip())
            elif key == "occurred_at":
                sets.append("occurred_at = ?")
                args.append(str(value or ""))
        if not sets:
            return existing
        # If kind changed without an explicit status, keep the stored status but
        # normalise it against the new kind's vocabulary.
        if "status" not in fields and "kind" in fields:
            sets.append("status = ?")
            args.append(normalize_status(existing["status"], new_kind))
        sets.append("updated_at = ?")
        args.append(_now())
        args.append(item_id)
        con = self._con()
        try:
            con.execute(f"UPDATE items SET {', '.join(sets)} WHERE id = ?", args)
            if reindex:
                vec = self.embedder.embed([f"{new_title}\n{new_body}"])[0]
                blob, norm = pack_vector(vec)
                con.execute(
                    """INSERT INTO embeddings (item_id, model, dim, norm, vector)
                       VALUES (?,?,?,?,?)
                       ON CONFLICT(item_id) DO UPDATE SET
                         model = excluded.model, dim = excluded.dim,
                         norm = excluded.norm, vector = excluded.vector""",
                    (item_id, self.embedder.name, len(vec), norm, blob),
                )
            con.commit()
        finally:
            con.close()
        return self.get_item(item_id)

    def delete_item(self, item_id: str) -> bool:
        con = self._con()
        try:
            row = con.execute("SELECT id FROM items WHERE id = ?", (item_id,)).fetchone()
            if not row:
                return False
            con.execute("DELETE FROM items WHERE id = ?", (item_id,))
            # Keep raw event item_ids honest.
            events = con.execute(
                "SELECT id, item_ids FROM capture_events WHERE item_ids LIKE ?", (f"%{item_id}%",)
            ).fetchall()
            for event in events:
                try:
                    ids = json.loads(event["item_ids"] or "[]")
                except (TypeError, json.JSONDecodeError):
                    continue
                if item_id in ids:
                    ids = [i for i in ids if i != item_id]
                    con.execute(
                        "UPDATE capture_events SET item_ids = ? WHERE id = ?",
                        (json.dumps(ids), event["id"]),
                    )
            con.commit()
            return True
        finally:
            con.close()

    def project_items(
        self,
        project: str,
        include_shared: bool = True,
        include_superseded: bool = False,
    ) -> list[dict]:
        proj = self.require_project(project)
        superseded_clause = "" if include_superseded else "AND i.superseded_by = ''"
        con = self._con()
        try:
            if include_shared:
                rows = con.execute(
                    f"""
                    SELECT i.*, p.name AS project_name, s.note AS share_note,
                           s.from_project_id AS share_from, 0 AS via_share
                    FROM items i
                    JOIN projects p ON p.id = i.project_id
                    LEFT JOIN shares s ON s.item_id = i.id AND s.to_project_id = ?
                    WHERE i.project_id = ? {superseded_clause}
                    UNION ALL
                    SELECT i.*, p.name AS project_name, s.note AS share_note,
                           s.from_project_id AS share_from, 1 AS via_share
                    FROM items i
                    JOIN projects p ON p.id = i.project_id
                    JOIN shares s ON s.item_id = i.id
                    WHERE s.to_project_id = ? {superseded_clause}
                    ORDER BY created_at DESC
                    """,
                    (proj["id"], proj["id"], proj["id"]),
                ).fetchall()
            else:
                rows = con.execute(
                    f"""SELECT i.*, p.name AS project_name, NULL AS share_note,
                               NULL AS share_from, 0 AS via_share
                        FROM items i JOIN projects p ON p.id = i.project_id
                        WHERE i.project_id = ? {superseded_clause}
                        ORDER BY i.created_at DESC""",
                    (proj["id"],),
                ).fetchall()
            out = []
            for r in rows:
                item = self._row_to_item(r)
                item["shared_in"] = bool(r["via_share"])
                item["share_note"] = r["share_note"] or ""
                item["origin_project_id"] = r["share_from"] or r["project_id"]
                item["is_superseded"] = bool(item.get("superseded_by"))
                out.append(item)
            return out
        finally:
            con.close()

    # ---------------------------------------------------------- item sources

    def add_item_source(
        self,
        item_id: str,
        event_id: str | None = None,
        url: str = "",
        title: str = "",
        source_app: str = "",
        captured_at: str = "",
    ) -> dict:
        if not self.get_item(item_id):
            raise ValueError(f"unknown item {item_id!r}")
        now = captured_at or _now()
        con = self._con()
        try:
            if event_id:
                existing = con.execute(
                    "SELECT id FROM item_sources WHERE item_id = ? AND event_id = ?",
                    (item_id, event_id),
                ).fetchone()
                if existing:
                    con.execute(
                        """UPDATE item_sources SET url = ?, title = ?, source_app = ?, captured_at = ?
                           WHERE id = ?""",
                        ((url or "").strip(), (title or "").strip(), (source_app or "").strip(), now, existing["id"]),
                    )
                    sid = existing["id"]
                else:
                    sid = _new_id("src")
                    con.execute(
                        """INSERT INTO item_sources
                           (id, item_id, event_id, url, title, source_app, captured_at)
                           VALUES (?,?,?,?,?,?,?)""",
                        (sid, item_id, event_id, (url or "").strip(), (title or "").strip(), (source_app or "").strip(), now),
                    )
            else:
                sid = _new_id("src")
                con.execute(
                    """INSERT INTO item_sources
                       (id, item_id, event_id, url, title, source_app, captured_at)
                       VALUES (?,?,?,?,?,?,?)""",
                    (sid, item_id, None, (url or "").strip(), (title or "").strip(), (source_app or "").strip(), now),
                )
            con.commit()
            row = con.execute("SELECT * FROM item_sources WHERE id = ?", (sid,)).fetchone()
            return dict(row)
        finally:
            con.close()

    def list_item_sources(self, item_id: str) -> list[dict]:
        con = self._con()
        try:
            rows = con.execute(
                "SELECT * FROM item_sources WHERE item_id = ? ORDER BY captured_at ASC, id ASC",
                (item_id,),
            ).fetchall()
            return [dict(r) for r in rows]
        finally:
            con.close()

    # -------------------------------------------------------------- relations

    def add_relation(
        self,
        from_item_id: str,
        to_item_id: str,
        relation: str,
        confidence: float = 0.0,
        note: str = "",
    ) -> dict:
        from .relations import RELATION_TYPES

        relation = (relation or "").strip().lower()
        if relation not in RELATION_TYPES:
            raise ValueError(f"unknown relation {relation!r}; valid: {', '.join(RELATION_TYPES)}")
        if from_item_id == to_item_id:
            raise ValueError("an item cannot be related to itself")
        con = self._con()
        try:
            rows = con.execute(
                "SELECT id, project_id FROM items WHERE id IN (?, ?)", (from_item_id, to_item_id)
            ).fetchall()
            by_id = {r["id"]: r for r in rows}
            if from_item_id not in by_id or to_item_id not in by_id:
                raise ValueError("both items must exist to create a relation")
            if by_id[from_item_id]["project_id"] != by_id[to_item_id]["project_id"]:
                raise ValueError("relations cannot cross project boundaries")
            existing = con.execute(
                """SELECT id FROM item_relations
                   WHERE from_item_id = ? AND to_item_id = ? AND relation = ?""",
                (from_item_id, to_item_id, relation),
            ).fetchone()
            conf = clamp(float(confidence))
            if existing:
                rid = existing["id"]
                con.execute(
                    """UPDATE item_relations
                       SET confidence = MAX(confidence, ?),
                           note = CASE WHEN ? != '' THEN ? ELSE note END
                       WHERE id = ?""",
                    (conf, note or "", note or "", rid),
                )
            else:
                rid = _new_id("rel")
                con.execute(
                    """INSERT INTO item_relations
                       (id, from_item_id, to_item_id, relation, confidence, note, created_at)
                       VALUES (?,?,?,?,?,?,?)""",
                    (rid, from_item_id, to_item_id, relation, conf, (note or "").strip(), _now()),
                )
            con.commit()
            row = con.execute("SELECT * FROM item_relations WHERE id = ?", (rid,)).fetchone()
            return dict(row)
        finally:
            con.close()

    def list_relations(
        self,
        project: str | None = None,
        item_id: str | None = None,
        relation: str | None = None,
        limit: int = 200,
    ) -> list[dict]:
        sql = """
            SELECT r.*, fi.title AS from_title, fi.status AS from_status,
                   ti.title AS to_title, ti.status AS to_status,
                   fi.project_id AS project_id,
                   CASE WHEN fi.superseded_by != '' THEN 1 ELSE 0 END AS from_superseded,
                   CASE WHEN ti.superseded_by != '' THEN 1 ELSE 0 END AS to_superseded
            FROM item_relations r
            JOIN items fi ON fi.id = r.from_item_id
            JOIN items ti ON ti.id = r.to_item_id
        """
        clauses: list[str] = []
        args: list[Any] = []
        if project:
            proj = self.require_project(project)
            clauses.append("fi.project_id = ? AND ti.project_id = ?")
            args.extend([proj["id"], proj["id"]])
        if item_id:
            clauses.append("(r.from_item_id = ? OR r.to_item_id = ?)")
            args.extend([item_id, item_id])
        if relation:
            clauses.append("r.relation = ?")
            args.append(relation.strip().lower())
        if clauses:
            sql += " WHERE " + " AND ".join(clauses)
        sql += " ORDER BY r.created_at DESC, r.id DESC LIMIT ?"
        args.append(max(1, int(limit)))
        con = self._con()
        try:
            rows = con.execute(sql, args).fetchall()
        finally:
            con.close()
        out = []
        for r in rows:
            item = dict(r)
            item["from_superseded"] = bool(item.get("from_superseded"))
            item["to_superseded"] = bool(item.get("to_superseded"))
            if item_id:
                if item["from_item_id"] == item_id:
                    item["direction"] = "outgoing"
                else:
                    item["direction"] = "incoming"
                if item["relation"] in ("contradicts", "supports", "related"):
                    item["direction"] = "symmetric"
            out.append(item)
        return out

    # ----------------------------------------------------------------- search

    def search(
        self,
        project: str,
        query: str,
        limit: int = 5,
        log: bool = True,
        kinds: Iterable[str] | None = None,
        statuses: Iterable[str] | None = None,
        include_superseded: bool = False,
    ) -> list[dict]:
        proj = self.require_project(project)
        query = (query or "").strip()
        if not query:
            raise ValueError("query is required")

        sql = """
            SELECT i.id, i.project_id, i.kind, i.status, i.title, i.body, i.tags,
                   i.created_at, i.updated_at, i.source_event_id, i.source_url,
                   i.source_app, i.confidence, i.superseded_by, i.occurred_at,
                   p.name AS project_name, e.vector, e.model,
                   s.id AS share_id, s.note AS share_note,
                   sp.name AS share_from_name
            FROM items i
            JOIN projects p ON p.id = i.project_id
            LEFT JOIN embeddings e ON e.item_id = i.id
            LEFT JOIN shares s ON s.item_id = i.id AND s.to_project_id = ?
            LEFT JOIN projects sp ON sp.id = s.from_project_id
            WHERE (i.project_id = ? OR s.id IS NOT NULL)
        """
        args: list[Any] = [proj["id"], proj["id"]]
        if not include_superseded:
            sql += " AND i.superseded_by = ''"
        kind_list = [normalize_kind(k) for k in (kinds or []) if str(k).strip()]
        if kind_list:
            sql += f" AND i.kind IN ({','.join('?' for _ in kind_list)})"
            args.extend(kind_list)
        status_list = [str(s).strip().lower() for s in (statuses or []) if str(s).strip()]
        if status_list:
            sql += f" AND i.status IN ({','.join('?' for _ in status_list)})"
            args.extend(status_list)
        con = self._con()
        try:
            # The candidate set: this project's items, plus items explicitly
            # shared into it. Isolation is decided here, before any scoring.
            rows = con.execute(sql, args).fetchall()
        finally:
            con.close()

        if not rows:
            if log:
                self._log_search(proj["id"], query, 0)
            return []

        qvec = self.embedder.embed([query])[0]
        qnorm = math.sqrt(sum(v * v for v in qvec)) or 1.0
        q_tokens = set(tokens(query))
        q_lower = " ".join(query.lower().split())

        scored = []
        for r in rows:
            semantic = 0.0
            if r["vector"]:
                vec = unpack_vector(r["vector"])
                if len(vec) == len(qvec):
                    dot = sum(a * b for a, b in zip(qvec, vec))
                    semantic = dot / qnorm
            haystack = f"{r['title'] or ''} {r['body'] or ''} {r['tags'] or ''}"
            item_tokens = set(tokens(haystack))
            overlap = 0.0
            matched_terms: list[str] = []
            if q_tokens and item_tokens:
                matched = q_tokens & item_tokens
                overlap = len(matched) / len(q_tokens)
                matched_terms = sorted(matched)
            phrase = 1.0 if len(q_lower) >= 4 and q_lower in haystack.lower() else 0.0
            lexical = clamp(0.85 * overlap + 0.15 * phrase)
            combined = clamp(0.72 * clamp(semantic) + 0.28 * lexical)
            if combined < MIN_SCORE or (semantic <= 0 and lexical <= 0):
                continue
            shared = r["share_id"] is not None
            scored.append(
                {
                    "id": r["id"],
                    "title": r["title"],
                    "body": r["body"],
                    "kind": r["kind"],
                    "status": r["status"],
                    "tags": [t for t in (r["tags"] or "").split(",") if t],
                    "created_at": r["created_at"],
                    "updated_at": r["updated_at"] or r["created_at"],
                    "project_id": r["project_id"],
                    "project": r["project_name"],
                    "shared": shared,
                    "shared_from": r["share_from_name"] if shared else None,
                    "share_note": (r["share_note"] or "") if shared else "",
                    "source_event_id": r["source_event_id"],
                    "source_url": r["source_url"] or "",
                    "source_app": r["source_app"] or "",
                    "confidence": float(r["confidence"]) if r["confidence"] is not None else 1.0,
                    "superseded_by": r["superseded_by"] or "",
                    "occurred_at": r["occurred_at"] or "",
                    "score": round(combined, 4),
                    "semantic_score": round(clamp(semantic), 4),
                    "lexical_score": round(lexical, 4),
                    "matched_terms": matched_terms[:6],
                }
            )
        scored.sort(key=lambda x: (x["score"], x["created_at"]), reverse=True)
        top = scored[: max(1, int(limit))]
        if log:
            self._log_search(proj["id"], query, len(top))
        return top

    def _log_search(self, project_id: str, query: str, count: int) -> None:
        con = self._con()
        try:
            con.execute(
                "INSERT INTO searches (id, project_id, query, result_count, created_at) VALUES (?,?,?,?,?)",
                (_new_id("qry"), project_id, query, count, _now()),
            )
            con.commit()
        finally:
            con.close()

    def recent_searches(self, limit: int = 10) -> list[dict]:
        con = self._con()
        try:
            rows = con.execute(
                """SELECT s.*, p.name AS project_name FROM searches s
                   JOIN projects p ON p.id = s.project_id
                   ORDER BY s.created_at DESC LIMIT ?""",
                (max(1, int(limit)),),
            ).fetchall()
            return [dict(r) for r in rows]
        finally:
            con.close()

    # ------------------------------------------------------------- context pack

    def context_pack(self, project: str, topic: str | None = None, limit: int = 8) -> str:
        proj = self.require_project(project)
        superseded_count = 0
        con = self._con()
        try:
            superseded_count = int(
                con.execute(
                    "SELECT COUNT(*) FROM items WHERE project_id = ? AND superseded_by != ''",
                    (proj["id"],),
                ).fetchone()[0]
            )
        finally:
            con.close()
        if topic and topic.strip():
            raw_items = self.search(proj["id"], topic, limit=max(limit, 8))
            for it in raw_items:
                it["_shared"] = bool(it.get("shared"))
                it["_shared_from"] = it.get("shared_from")
        else:
            all_items = self.project_items(proj["id"], include_shared=True, include_superseded=False)
            raw_items = []
            for it in all_items:
                cp = dict(it)
                cp["status"] = it.get("status") or KIND_DEFAULT_STATUS.get(it.get("kind"), "user_note")
                cp["_shared"] = bool(it.get("shared_in"))
                cp["_shared_from"] = it["project"] if it.get("shared_in") else None
                cp["score"] = 0.0
                raw_items.append(cp)
            raw_items.sort(
                key=lambda it: (
                    status_rank(it.get("status") or ""),
                    -float(it.get("confidence") or 1.0),
                    it.get("created_at") or "",
                )
            )
        items = raw_items[: max(1, int(limit))]

        lines = [f"# Context pack: {proj['name']}", ""]
        if proj.get("description"):
            lines += [proj["description"], ""]
        if proj.get("keywords"):
            lines += [f"Keywords: {', '.join(proj['keywords'])}", ""]
        if topic:
            lines += [f"_Focused on: {topic}_", ""]
        lines.append(f"{len(items)} item(s), generated {_now()}")
        if superseded_count:
            lines.append(f"{superseded_count} superseded item(s) archived")
        lines.append("")
        if not items:
            lines.append("_Nothing stored for this project yet._")
            return "\n".join(lines)

        sections: list[tuple[str, list[dict]]] = [
            (
                "Current memory",
                [
                    it for it in items
                    if it.get("status") in
                    ("confirmed_decision", "constraint", "requirement", "verified_discovery",
                     "completed_implementation", "sourced_finding", "user_note")
                ],
            ),
            (
                "Open questions and ideas",
                [it for it in items if it.get("status") in ("unresolved_question", "possible_idea")],
            ),
            (
                "AI suggestions (unverified)",
                [it for it in items if it.get("status") == "ai_suggestion"],
            ),
            ("Recent activity", [it for it in items if it.get("status") == "activity"]),
        ]
        emitted: set[str] = set()
        for section_title, section_items in sections:
            if not section_items:
                continue
            lines.append(f"## {section_title}")
            lines.append("")
            for it in section_items:
                emitted.add(it["id"])
                origin = f" · shared from {it['_shared_from']}" if it.get("_shared") and it.get("_shared_from") else ""
                lines.append(f"### {it['title']}")
                status = it.get("status") or KIND_DEFAULT_STATUS.get(it.get("kind"), "user_note")
                label = STATUS_LABELS.get(status, status.replace("_", " "))
                date = (it.get("occurred_at") or it.get("created_at") or "")[:10]
                meta_parts = [label, it.get("kind") or "note", date]
                meta_parts.append(f"confidence {float(it.get('confidence') or 1.0):.2f}")
                if it.get("source_app"):
                    meta_parts.append(f"source: {it['source_app']}")
                if it.get("source_url"):
                    meta_parts.append(it["source_url"])
                if it.get("tags"):
                    meta_parts.append("tags: " + ", ".join(it["tags"]))
                meta = " · ".join(p for p in meta_parts if p) + origin
                if topic and it.get("score"):
                    meta += f" · relevance {it['score']:.2f}"
                lines.append(f"_{meta}_")
                lines.append("")
                lines.append(it["body"])
                lines.append("")
        # Any unknown status still appears at the end.
        leftovers = [it for it in items if it["id"] not in emitted]
        for it in leftovers:
            lines.append(f"## {it['title']}")
            lines.append(f"_{it.get('status') or 'memory'} · {it.get('kind') or 'note'}_")
            lines.append("")
            lines.append(it["body"])
            lines.append("")
        return "\n".join(lines).rstrip() + "\n"

    # ------------------------------------------------------------------ shares

    def share_item(self, item_id: str, to_project: str, note: str = "") -> dict:
        target = self.require_project(to_project)
        con = self._con()
        try:
            item = con.execute(
                """SELECT i.*, p.name AS project_name FROM items i
                   JOIN projects p ON p.id = i.project_id WHERE i.id = ?""",
                (item_id,),
            ).fetchone()
            if not item:
                raise ValueError(f"unknown item {item_id!r}")
            if item["project_id"] == target["id"]:
                raise ValueError("item already belongs to that project")
            now = _now()
            con.execute(
                """INSERT INTO shares (id, item_id, from_project_id, to_project_id, note, created_at)
                   VALUES (?,?,?,?,?,?)
                   ON CONFLICT(item_id, to_project_id) DO UPDATE SET note = excluded.note""",
                (_new_id("shr"), item_id, item["project_id"], target["id"], (note or "").strip(), now),
            )
            con.commit()
            share_id = con.execute(
                "SELECT id FROM shares WHERE item_id = ? AND to_project_id = ?",
                (item_id, target["id"]),
            ).fetchone()["id"]
            return {
                "share_id": share_id,
                "item_id": item_id,
                "item_title": item["title"],
                "from_project": item["project_name"],
                "to_project": target["name"],
                "note": note.strip() if note else "",
                "created_at": now,
            }
        finally:
            con.close()

    def unshare_item(self, item_id: str, to_project: str | None = None) -> dict:
        """Remove explicit sharing of an item (all targets or one project)."""
        if not self.get_item(item_id):
            raise ValueError(f"unknown item {item_id!r}")
        con = self._con()
        try:
            if to_project:
                target = self.require_project(to_project)
                rows = con.execute(
                    """SELECT s.id, p.name AS to_project FROM shares s
                       JOIN projects p ON p.id = s.to_project_id
                       WHERE s.item_id = ? AND s.to_project_id = ?""",
                    (item_id, target["id"]),
                ).fetchall()
                con.execute(
                    "DELETE FROM shares WHERE item_id = ? AND to_project_id = ?",
                    (item_id, target["id"]),
                )
            else:
                rows = con.execute(
                    """SELECT s.id, p.name AS to_project FROM shares s
                       JOIN projects p ON p.id = s.to_project_id WHERE s.item_id = ?""",
                    (item_id,),
                ).fetchall()
                con.execute("DELETE FROM shares WHERE item_id = ?", (item_id,))
            con.commit()
            return {
                "item_id": item_id,
                "removed": len(rows),
                "unshared_from": [r["to_project"] for r in rows],
            }
        finally:
            con.close()

    def list_shares(self, project: str | None = None) -> list[dict]:
        con = self._con()
        try:
            sql = """
                SELECT s.id, s.note, s.created_at, s.item_id,
                       i.title, i.kind, i.status,
                       fp.name AS from_project, tp.name AS to_project
                FROM shares s
                JOIN items i ON i.id = s.item_id
                JOIN projects fp ON fp.id = s.from_project_id
                JOIN projects tp ON tp.id = s.to_project_id
            """
            args: tuple = ()
            if project:
                proj = self.require_project(project)
                sql += " WHERE s.from_project_id = ? OR s.to_project_id = ?"
                args = (proj["id"], proj["id"])
            sql += " ORDER BY s.created_at DESC"
            return [dict(r) for r in con.execute(sql, args).fetchall()]
        finally:
            con.close()

    # ------------------------------------------------------- project overview

    def project_status(self, project: str) -> dict:
        proj = self.require_project(project)
        items_all = self.project_items(proj["id"], include_shared=False, include_superseded=True)
        active = [it for it in items_all if not it.get("superseded_by")]
        superseded = [it for it in items_all if it.get("superseded_by")]
        by_status: Counter = Counter(it.get("status") or "user_note" for it in active)
        by_kind: Counter = Counter(it.get("kind") or "note" for it in active)
        relations = self.list_relations(proj["id"])
        conflicts = [
            r for r in relations
            if r["relation"] == "contradicts" and not r["from_superseded"] and not r["to_superseded"]
        ]

        def brief(it: dict) -> dict:
            return {
                "id": it["id"],
                "title": it["title"],
                "status": it.get("status"),
                "kind": it.get("kind"),
                "confidence": it.get("confidence", 1.0),
                "occurred_at": it.get("occurred_at") or it.get("created_at"),
                "source_url": it.get("source_url") or "",
                "source_app": it.get("source_app") or "",
            }

        decisions = sorted(
            [it for it in active if it.get("status") in ("confirmed_decision", "constraint", "requirement")],
            key=lambda it: (status_rank(it.get("status") or ""), it.get("created_at") or ""),
            reverse=False,
        )[:12]
        questions = [
            it for it in active if it.get("status") == "unresolved_question"
        ][:12]
        ideas = [it for it in active if it.get("status") == "possible_idea"][:12]
        suggestions = [it for it in active if it.get("status") == "ai_suggestion"][:12]
        recent = sorted(active, key=lambda it: it.get("created_at") or "", reverse=True)[:6]

        con = self._con()
        try:
            event_rows = con.execute(
                "SELECT status, COUNT(*) AS n FROM capture_events WHERE project_id = ? GROUP BY status",
                (proj["id"],),
            ).fetchall()
            event_counts = {r["status"]: int(r["n"]) for r in event_rows}
            inbox_count = int(
                con.execute("SELECT COUNT(*) FROM capture_events WHERE status = 'needs_review'").fetchone()[0]
            )
            pending_count = int(
                con.execute("SELECT COUNT(*) FROM capture_events WHERE status = 'pending'").fetchone()[0]
            )
            last_event = con.execute(
                "SELECT MAX(captured_at) FROM capture_events WHERE project_id = ?", (proj["id"],)
            ).fetchone()[0]
            feedback_count = int(
                con.execute(
                    "SELECT COUNT(*) FROM classification_feedback WHERE project_id = ?", (proj["id"],)
                ).fetchone()[0]
            )
        finally:
            con.close()
        timestamps = [it.get("updated_at") or it.get("created_at") or "" for it in active] + [last_event or ""]
        last_activity = max([t for t in timestamps if t] or [proj.get("created_at") or ""])
        return {
            "project": {
                "id": proj["id"],
                "name": proj["name"],
                "description": proj.get("description", ""),
                "keywords": proj.get("keywords", []),
                "auto_capture": proj.get("auto_capture", True),
                "allowed_sources": proj.get("allowed_sources", []),
                "created_at": proj.get("created_at"),
            },
            "counts": {
                "items_active": len(active),
                "items_superseded": len(superseded),
                "by_status": dict(by_status),
                "by_kind": dict(by_kind),
                "relations": len(relations),
                "conflicts": len(conflicts),
                "events_by_status": event_counts,
                "inbox": inbox_count,
                "pending": pending_count,
                "feedback": feedback_count,
            },
            "decisions": [brief(it) for it in decisions],
            "open_questions": [brief(it) for it in questions],
            "possible_ideas": [brief(it) for it in ideas],
            "ai_suggestions": [brief(it) for it in suggestions],
            "conflicts": conflicts,
            "recent": [brief(it) for it in recent],
            "last_activity": last_activity,
            "keywords_suggestion": self.suggest_keywords(proj["id"], limit=10),
        }

    def suggest_keywords(self, project: str, limit: int = 10) -> list[str]:
        proj = self.require_project(project)
        counter: Counter = Counter()
        con = self._con()
        try:
            titles = [r["title"] for r in con.execute(
                "SELECT title FROM items WHERE project_id = ? AND superseded_by = ''", (proj["id"],)
            ).fetchall()]
            tags = [r["tags"] for r in con.execute(
                "SELECT tags FROM items WHERE project_id = ? AND superseded_by = ''", (proj["id"],)
            ).fetchall()]
            event_titles = [r["title"] for r in con.execute(
                "SELECT title FROM capture_events WHERE project_id = ?", (proj["id"],)
            ).fetchall()]
        finally:
            con.close()
        existing = {t.lower() for t in proj.get("keywords", [])}
        for text, weight in [
            (proj.get("name", ""), 3),
            (proj.get("description", ""), 2),
            (" ".join(titles), 2),
            (" ".join(tags), 2),
            (" ".join(t or "" for t in event_titles), 1),
        ]:
            for term in tokens(text):
                if len(term) < 3 or term in existing:
                    continue
                counter[term] += weight
        return [word for word, _ in counter.most_common(limit)]

    # ------------------------------------------------------------- data rights

    def export_data(self, project: str | None = None, include_events: bool = True) -> dict:
        proj = self.require_project(project) if project else None
        con = self._con()
        try:
            if proj:
                projects = [_parse_project_row(con.execute("SELECT * FROM projects WHERE id = ?", (proj["id"],)).fetchone())]
                item_rows = con.execute(
                    """SELECT i.*, p.name AS project_name FROM items i
                       JOIN projects p ON p.id = i.project_id
                       WHERE i.project_id = ? ORDER BY i.created_at ASC""",
                    (proj["id"],),
                ).fetchall()
                items = [self._row_to_item(r) for r in item_rows]
                ids = [it["id"] for it in items]
                if ids:
                    marks = ",".join("?" for _ in ids)
                    source_rows = con.execute(
                        f"SELECT * FROM item_sources WHERE item_id IN ({marks}) ORDER BY captured_at ASC", ids
                    ).fetchall()
                    relation_rows = con.execute(
                        f"""SELECT * FROM item_relations
                            WHERE from_item_id IN ({marks}) AND to_item_id IN ({marks})""",
                        ids + ids,
                    ).fetchall()
                else:
                    source_rows, relation_rows = [], []
                share_rows = con.execute(
                    """SELECT s.*, fp.name AS from_project, tp.name AS to_project
                       FROM shares s JOIN projects fp ON fp.id = s.from_project_id
                       JOIN projects tp ON tp.id = s.to_project_id
                       WHERE s.from_project_id = ?""",
                    (proj["id"],),
                ).fetchall()
                event_rows = con.execute(
                    "SELECT * FROM capture_events WHERE project_id = ? OR requested_project_id = ? ORDER BY captured_at ASC",
                    (proj["id"], proj["id"]),
                ).fetchall()
                feedback_rows = con.execute(
                    "SELECT * FROM classification_feedback WHERE project_id = ? ORDER BY created_at ASC",
                    (proj["id"],),
                ).fetchall()
            else:
                projects = [_parse_project_row(r) for r in con.execute("SELECT * FROM projects ORDER BY created_at ASC").fetchall()]
                item_rows = con.execute(
                    "SELECT i.*, p.name AS project_name FROM items i JOIN projects p ON p.id = i.project_id ORDER BY i.created_at ASC"
                ).fetchall()
                items = [self._row_to_item(r) for r in item_rows]
                source_rows = con.execute("SELECT * FROM item_sources ORDER BY captured_at ASC").fetchall()
                relation_rows = con.execute("SELECT * FROM item_relations ORDER BY created_at ASC").fetchall()
                share_rows = con.execute(
                    """SELECT s.*, fp.name AS from_project, tp.name AS to_project
                       FROM shares s JOIN projects fp ON fp.id = s.from_project_id
                       JOIN projects tp ON tp.id = s.to_project_id ORDER BY s.created_at ASC"""
                ).fetchall()
                event_rows = con.execute("SELECT * FROM capture_events ORDER BY captured_at ASC").fetchall()
                feedback_rows = con.execute("SELECT * FROM classification_feedback ORDER BY created_at ASC").fetchall()
        finally:
            con.close()

        events: list[dict] = []
        if include_events:
            for row in event_rows:
                ev = dict(row)
                for col, default in (("metadata", {}), ("context", {}), ("item_ids", [])):
                    try:
                        ev[col] = json.loads(ev.get(col) or ("[]" if col == "item_ids" else "{}"))
                    except (TypeError, json.JSONDecodeError):
                        ev[col] = default
                events.append(ev)
        return {
            "format": "contextbridge-export",
            "version": 1,
            "exported_at": _now(),
            "scope": {"project": proj["name"] if proj else "all"},
            "projects": projects,
            "items": items,
            "item_sources": [dict(r) for r in source_rows],
            "relations": [dict(r) for r in relation_rows],
            "shares": [dict(r) for r in share_rows],
            "events": events,
            "feedback": [dict(r) for r in feedback_rows],
            "settings": self.get_settings(),
        }

    # ------------------------------------------------------------- maintenance

    def stats(self) -> dict:
        con = self._con()
        try:
            def one(sql: str) -> int:
                return int(con.execute(sql).fetchone()[0])

            return {
                "projects": one("SELECT COUNT(*) FROM projects"),
                "items": one("SELECT COUNT(*) FROM items"),
                "active_items": one("SELECT COUNT(*) FROM items WHERE superseded_by = ''"),
                "superseded_items": one("SELECT COUNT(*) FROM items WHERE superseded_by != ''"),
                "shares": one("SELECT COUNT(*) FROM shares"),
                "searches": one("SELECT COUNT(*) FROM searches"),
                "relations": one("SELECT COUNT(*) FROM item_relations"),
                "capture_events": one("SELECT COUNT(*) FROM capture_events"),
                "events_pending": one("SELECT COUNT(*) FROM capture_events WHERE status = 'pending'"),
                "inbox": one("SELECT COUNT(*) FROM capture_events WHERE status = 'needs_review'"),
                "embedder": self.embedder.name,
                "dim": self.embedder.dim,
                "db_path": str(self.path),
            }
        finally:
            con.close()

    def ensure_index(self) -> int:
        """Re-embed items whose stored vector came from a different model."""
        con = self._con()
        try:
            rows = con.execute(
                """SELECT i.id, i.title, i.body, e.model FROM items i
                   LEFT JOIN embeddings e ON e.item_id = i.id
                   WHERE e.item_id IS NULL OR e.model != ?""",
                (self.embedder.name,),
            ).fetchall()
            for r in rows:
                vec = self.embedder.embed([f"{r['title']}\n{r['body']}"])[0]
                blob, norm = pack_vector(vec)
                con.execute(
                    """INSERT INTO embeddings (item_id, model, dim, norm, vector)
                       VALUES (?,?,?,?,?)
                       ON CONFLICT(item_id) DO UPDATE SET
                         model = excluded.model, dim = excluded.dim,
                         norm = excluded.norm, vector = excluded.vector""",
                    (r["id"], self.embedder.name, len(vec), norm, blob),
                )
            con.execute("DELETE FROM embeddings WHERE item_id NOT IN (SELECT id FROM items)")
            # Event embeddings are optional; keep them on the current model too.
            # Write on the same connection: ensure_index may already hold the
            # SQLite write lock from re-embedding items above.
            try:
                from .classify import event_text_for_embedding

                ev_rows = con.execute(
                    """SELECT c.id, c.source, c.source_kind, c.url, c.title, c.content,
                              c.metadata, c.context, e.model
                       FROM capture_events c LEFT JOIN event_embeddings e ON e.event_id = c.id
                       WHERE e.event_id IS NULL OR e.model != ?""",
                    (self.embedder.name,),
                ).fetchall()
                for row in ev_rows:
                    ev = dict(row)
                    try:
                        ev["metadata"] = json.loads(ev.get("metadata") or "{}")
                        ev["context"] = json.loads(ev.get("context") or "{}")
                    except (TypeError, json.JSONDecodeError):
                        ev["metadata"], ev["context"] = {}, {}
                    text = event_text_for_embedding(ev) or ev.get("title") or ev.get("content") or ""
                    if not text.strip():
                        continue
                    vec = self.embedder.embed([text])[0]
                    blob, norm = pack_vector(vec)
                    con.execute(
                        """INSERT INTO event_embeddings (event_id, model, dim, norm, vector)
                           VALUES (?,?,?,?,?)
                           ON CONFLICT(event_id) DO UPDATE SET
                             model=excluded.model, dim=excluded.dim,
                             norm=excluded.norm, vector=excluded.vector""",
                        (ev["id"], self.embedder.name, len(vec), norm, blob),
                    )
                con.execute(
                    "DELETE FROM event_embeddings WHERE event_id NOT IN (SELECT id FROM capture_events)"
                )
            except Exception:
                pass  # event embeddings are a cache; never block startup
            con.commit()
            return len(rows)
        finally:
            con.close()
