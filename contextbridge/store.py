"""ContextBridge core: projects, items, project-scoped search, explicit shares.

The isolation rule lives here, in SQL. A search inside project P builds its
candidate set with a WHERE clause (own items, or items explicitly shared into
P). Nothing outside that set is ever scored, so there is no post-filtering
step that could leak another project's text.
"""

from __future__ import annotations

import math
import secrets
import hashlib
from array import array
from datetime import datetime, timezone
from typing import Iterable

from . import db as dbmod
from .embeddings import load_embedder

MIN_SCORE = 0.05


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _new_id(prefix: str) -> str:
    return f"{prefix}_{secrets.token_hex(6)}"


def _pack(vec: list[float]) -> tuple[bytes, float]:
    norm = math.sqrt(sum(v * v for v in vec)) or 1.0
    return array("f", [v / norm for v in vec]).tobytes(), norm


def _unpack(blob: bytes) -> list[float]:
    a = array("f")
    a.frombytes(blob)
    return list(a)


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
        return {
            "id": row["id"],
            "project_id": row["project_id"],
            "project": row["project_name"] if "project_name" in row.keys() else None,
            "kind": row["kind"],
            "title": row["title"],
            "body": row["body"],
            "tags": [t for t in (row["tags"] or "").split(",") if t],
            "created_at": row["created_at"],
        }

    # --------------------------------------------------------------- projects

    def list_projects(self) -> list[dict]:
        con = self._con()
        try:
            rows = con.execute(
                """
                SELECT p.id, p.name, p.description, p.created_at,
                       (SELECT COUNT(*) FROM items i WHERE i.project_id = p.id) AS item_count,
                       (SELECT COUNT(*) FROM shares s WHERE s.to_project_id = p.id) AS shared_in,
                       (SELECT COUNT(*) FROM shares s WHERE s.from_project_id = p.id) AS shared_out
                FROM projects p
                ORDER BY p.created_at ASC
                """
            ).fetchall()
            return [dict(r) for r in rows]
        finally:
            con.close()

    def get_project(self, name_or_id: str) -> dict | None:
        con = self._con()
        try:
            row = con.execute(
                "SELECT * FROM projects WHERE id = ? OR name = ? COLLATE NOCASE",
                (name_or_id, name_or_id),
            ).fetchone()
            return dict(row) if row else None
        finally:
            con.close()

    def create_project(self, name: str, description: str = "") -> dict:
        name = (name or "").strip()
        if not name:
            raise ValueError("project name is required")
        con = self._con()
        try:
            pid = _new_id("prj")
            try:
                con.execute(
                    "INSERT INTO projects (id, name, description, created_at) VALUES (?,?,?,?)",
                    (pid, name, (description or "").strip(), _now()),
                )
            except Exception as exc:  # sqlite3.IntegrityError on the unique name
                if "UNIQUE" in str(exc):
                    raise ValueError(f"project {name!r} already exists") from exc
                raise
            con.commit()
            return {"id": pid, "name": name, "description": description, "created_at": _now()}
        finally:
            con.close()

    def require_project(self, name_or_id: str) -> dict:
        project = self.get_project(name_or_id)
        if not project:
            known = ", ".join(p["name"] for p in self.list_projects()) or "(none yet)"
            raise ValueError(f"unknown project {name_or_id!r}. Existing projects: {known}")
        return project

    # ------------------------------------------------------------------ items

    def save_item(
        self,
        project: str,
        title: str,
        body: str,
        kind: str = "note",
        tags: Iterable[str] | str | None = None,
    ) -> dict:
        proj = self.require_project(project)
        title = (title or "").strip()
        body = (body or "").strip()
        if not title:
            raise ValueError("title is required")
        if not body:
            raise ValueError("body is required")
        if isinstance(tags, str):
            tag_list = [t.strip() for t in tags.split(",") if t.strip()]
        else:
            tag_list = [str(t).strip() for t in (tags or []) if str(t).strip()]

        vec = self.embedder.embed([f"{title}\n{body}"])[0]
        blob, norm = _pack(vec)

        con = self._con()
        try:
            iid = _new_id("itm")
            now = _now()
            con.execute(
                """INSERT INTO items (id, project_id, kind, title, body, tags, created_at, updated_at)
                   VALUES (?,?,?,?,?,?,?,?)""",
                (iid, proj["id"], kind or "note", title, body, ",".join(tag_list), now, now),
            )
            con.execute(
                "INSERT INTO embeddings (item_id, model, dim, norm, vector) VALUES (?,?,?,?,?)",
                (iid, self.embedder.name, len(vec), norm, blob),
            )
            con.commit()
        finally:
            con.close()
        return {
            "id": iid,
            "project_id": proj["id"],
            "project": proj["name"],
            "kind": kind or "note",
            "title": title,
            "body": body,
            "tags": tag_list,
            "created_at": now,
        }


    def save_activity(self, project: str, title: str, body: str, source: str = "app", tags="activity") -> dict:
        """Save automatically captured activity once; repeated DOM mutations are deduplicated."""
        proj = self.require_project(project)
        title = (title or "Activity").strip()[:180]
        body = (body or "").strip()[:12000]
        source = (source or "app").strip()[:100]
        if not body:
            raise ValueError("activity body is required")
        canonical = "\n".join((proj["id"], source, title, body))
        fingerprint = hashlib.sha256(canonical.encode("utf-8", "ignore")).hexdigest()
        con = self._con()
        try:
            row = con.execute(
                "SELECT i.* FROM capture_dedupe d JOIN items i ON i.id=d.item_id WHERE d.fingerprint=?",
                (fingerprint,),
            ).fetchone()
            if row:
                return {**self._row_to_item(row), "duplicate": True}
        finally:
            con.close()
        item = self.save_item(proj["id"], title, body, kind="activity", tags=f"{tags},{source}")
        con = self._con()
        try:
            con.execute("INSERT OR IGNORE INTO capture_dedupe(fingerprint,item_id,captured_at) VALUES(?,?,?)",
                        (fingerprint, item["id"], _now()))
            con.commit()
        finally:
            con.close()
        item["duplicate"] = False
        return item

    def project_items(self, project: str, include_shared: bool = True) -> list[dict]:
        proj = self.require_project(project)
        con = self._con()
        try:
            if include_shared:
                rows = con.execute(
                    """
                    SELECT i.*, p.name AS project_name, s.note AS share_note,
                           s.from_project_id AS share_from, 0 AS via_share
                    FROM items i
                    JOIN projects p ON p.id = i.project_id
                    LEFT JOIN shares s ON s.item_id = i.id AND s.to_project_id = ?
                    WHERE i.project_id = ?
                    UNION ALL
                    SELECT i.*, p.name AS project_name, s.note AS share_note,
                           s.from_project_id AS share_from, 1 AS via_share
                    FROM items i
                    JOIN projects p ON p.id = i.project_id
                    JOIN shares s ON s.item_id = i.id
                    WHERE s.to_project_id = ?
                    ORDER BY created_at DESC
                    """,
                    (proj["id"], proj["id"], proj["id"]),
                ).fetchall()
            else:
                rows = con.execute(
                    """SELECT i.*, p.name AS project_name, NULL AS share_note,
                              NULL AS share_from, 0 AS via_share
                       FROM items i JOIN projects p ON p.id = i.project_id
                       WHERE i.project_id = ? ORDER BY i.created_at DESC""",
                    (proj["id"],),
                ).fetchall()
            out = []
            for r in rows:
                item = self._row_to_item(r)
                item["shared_in"] = bool(r["via_share"])
                item["share_note"] = r["share_note"] or ""
                item["origin_project_id"] = r["share_from"] or r["project_id"]
                out.append(item)
            return out
        finally:
            con.close()

    # ----------------------------------------------------------------- search

    def search(self, project: str, query: str, limit: int = 5, log: bool = True) -> list[dict]:
        proj = self.require_project(project)
        query = (query or "").strip()
        if not query:
            raise ValueError("query is required")

        con = self._con()
        try:
            # The candidate set: this project's items, plus items explicitly
            # shared into it. Isolation is decided here, before any scoring.
            rows = con.execute(
                """
                SELECT i.id, i.project_id, i.kind, i.title, i.body, i.tags, i.created_at,
                       p.name AS project_name, e.vector, e.model,
                       s.id AS share_id, s.note AS share_note,
                       sp.name AS share_from_name
                FROM items i
                JOIN projects p ON p.id = i.project_id
                JOIN embeddings e ON e.item_id = i.id
                LEFT JOIN shares s ON s.item_id = i.id AND s.to_project_id = ?
                LEFT JOIN projects sp ON sp.id = s.from_project_id
                WHERE i.project_id = ? OR s.id IS NOT NULL
                """,
                (proj["id"], proj["id"]),
            ).fetchall()
        finally:
            con.close()

        if not rows:
            if log:
                self._log_search(proj["id"], query, 0)
            return []

        qvec = self.embedder.embed([query])[0]
        qnorm = math.sqrt(sum(v * v for v in qvec)) or 1.0

        scored = []
        for r in rows:
            vec = _unpack(r["vector"])
            if len(vec) != len(qvec):
                continue  # stale index; ensure_index() fixes this on next start
            dot = sum(a * b for a, b in zip(qvec, vec))
            score = dot / qnorm
            if score < MIN_SCORE:
                continue
            shared = r["share_id"] is not None
            scored.append(
                {
                    "id": r["id"],
                    "title": r["title"],
                    "body": r["body"],
                    "kind": r["kind"],
                    "tags": [t for t in (r["tags"] or "").split(",") if t],
                    "created_at": r["created_at"],
                    "project_id": r["project_id"],
                    "project": r["project_name"],
                    "shared": shared,
                    "shared_from": r["share_from_name"] if shared else None,
                    "share_note": (r["share_note"] or "") if shared else "",
                    "score": round(score, 4),
                }
            )
        scored.sort(key=lambda x: x["score"], reverse=True)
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
                (limit,),
            ).fetchall()
            return [dict(r) for r in rows]
        finally:
            con.close()

    # ------------------------------------------------------------- context pack

    def context_pack(self, project: str, topic: str | None = None, limit: int = 8) -> str:
        proj = self.require_project(project)
        if topic and topic.strip():
            items = self.search(proj["id"], topic, limit=limit)
        else:
            items = self.project_items(proj["id"])[:limit]
            for it in items:
                it["shared"] = it.get("shared_in", False)
                it["shared_from"] = it["project"] if it["shared"] else None

        lines = [f"# Context pack: {proj['name']}", ""]
        if proj.get("description"):
            lines += [proj["description"], ""]
        if topic:
            lines += [f"_Focused on: {topic}_", ""]
        lines.append(f"{len(items)} item(s), generated {_now()}")
        lines.append("")
        if not items:
            lines.append("_Nothing stored for this project yet._")
            return "\n".join(lines)

        for it in items:
            origin = f" (shared from {it['shared_from']})" if it.get("shared") else ""
            lines.append(f"## {it['title']}")
            meta = f"{it['kind']} · {it['created_at'][:10]}{origin}"
            if it.get("tags"):
                meta += " · " + ", ".join(it["tags"])
            lines.append(f"_{meta}_")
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
            return {
                "share_id": con.execute(
                    "SELECT id FROM shares WHERE item_id = ? AND to_project_id = ?",
                    (item_id, target["id"]),
                ).fetchone()["id"],
                "item_id": item_id,
                "item_title": item["title"],
                "from_project": item["project_name"],
                "to_project": target["name"],
                "note": note,
                "created_at": now,
            }
        finally:
            con.close()

    def unshare_item(self, item_id: str, to_project: str) -> dict:
        """Revoke one explicit share without deleting the source item."""
        target = self.require_project(to_project)
        con = self._con()
        try:
            row = con.execute(
                """SELECT s.id, i.title, fp.name AS from_project, tp.name AS to_project
                   FROM shares s
                   JOIN items i ON i.id = s.item_id
                   JOIN projects fp ON fp.id = s.from_project_id
                   JOIN projects tp ON tp.id = s.to_project_id
                   WHERE s.item_id = ? AND s.to_project_id = ?""",
                (item_id, target["id"]),
            ).fetchone()
            if not row:
                raise ValueError("that item is not shared into the target project")
            con.execute("DELETE FROM shares WHERE id = ?", (row["id"],))
            con.commit()
            return {
                "item_id": item_id,
                "item_title": row["title"],
                "from_project": row["from_project"],
                "to_project": row["to_project"],
                "revoked": True,
            }
        finally:
            con.close()

    def list_shares(self, project: str | None = None) -> list[dict]:
        con = self._con()
        try:
            sql = """
                SELECT s.id, s.note, s.created_at, s.item_id,
                       i.title, i.kind,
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

    # ------------------------------------------------------------- maintenance

    def stats(self) -> dict:
        con = self._con()
        try:
            def one(sql: str) -> int:
                return int(con.execute(sql).fetchone()[0])

            return {
                "projects": one("SELECT COUNT(*) FROM projects"),
                "items": one("SELECT COUNT(*) FROM items"),
                "shares": one("SELECT COUNT(*) FROM shares"),
                "searches": one("SELECT COUNT(*) FROM searches"),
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
                blob, norm = _pack(vec)
                con.execute(
                    """INSERT INTO embeddings (item_id, model, dim, norm, vector)
                       VALUES (?,?,?,?,?)
                       ON CONFLICT(item_id) DO UPDATE SET
                         model = excluded.model, dim = excluded.dim,
                         norm = excluded.norm, vector = excluded.vector""",
                    (r["id"], self.embedder.name, len(vec), norm, blob),
                )
            con.commit()
            return len(rows)
        finally:
            con.close()
