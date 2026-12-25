"""Raw capture-event repository (stage 1 of memory) and classification feedback."""

from __future__ import annotations

import json
import secrets
from datetime import datetime, timezone

from .vectors import pack_vector, unpack_vector

EVENT_COLUMNS = (
    "id", "source", "source_kind", "url", "title", "content", "metadata", "context",
    "occurred_at", "captured_at", "requested_project_id", "project_id", "status",
    "relevance", "confidence", "classification_reason", "fingerprint", "attempts",
    "error", "processed_at", "item_ids", "corrected",
)

JSON_COLUMNS = {"metadata", "context", "item_ids"}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _new_id(prefix: str) -> str:
    return f"{prefix}_{secrets.token_hex(6)}"


class EventRepository:
    def __init__(self, store) -> None:
        self.store = store

    # ------------------------------------------------------------------ rows
    def _row(self, row) -> dict | None:
        if row is None:
            return None
        out = dict(row)
        for col in JSON_COLUMNS:
            raw = out.get(col)
            try:
                out[col] = json.loads(raw) if raw else ([] if col == "item_ids" else {})
            except (TypeError, json.JSONDecodeError):
                out[col] = [] if col == "item_ids" else {}
        if out.get("project_id") is None:
            out["project_id"] = None
        return out

    def get(self, event_id: str) -> dict | None:
        con = self.store._con()
        try:
            row = con.execute("SELECT * FROM capture_events WHERE id = ?", (event_id,)).fetchone()
            return self._row(row)
        finally:
            con.close()

    def get_by_fingerprint(self, fingerprint: str) -> dict | None:
        con = self.store._con()
        try:
            row = con.execute(
                "SELECT * FROM capture_events WHERE fingerprint = ?", (fingerprint,)
            ).fetchone()
            return self._row(row)
        finally:
            con.close()

    def create(self, data: dict) -> dict:
        event_id = data.get("id") or _new_id("evt")
        con = self.store._con()
        try:
            con.execute(
                """INSERT INTO capture_events
                   (id, source, source_kind, url, title, content, metadata, context,
                    occurred_at, captured_at, requested_project_id, project_id, status,
                    relevance, confidence, classification_reason, fingerprint, attempts,
                    error, processed_at, item_ids, corrected)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    event_id,
                    data.get("source") or "api",
                    data.get("source_kind") or "",
                    data.get("url") or "",
                    data.get("title") or "",
                    data.get("content") or "",
                    json.dumps(data.get("metadata") or {}, ensure_ascii=False),
                    json.dumps(data.get("context") or {}, ensure_ascii=False),
                    data.get("occurred_at") or _now(),
                    data.get("captured_at") or _now(),
                    data.get("requested_project_id") or "",
                    data.get("project_id"),
                    data.get("status") or "pending",
                    float(data.get("relevance") or 0),
                    float(data.get("confidence") or 0),
                    data.get("classification_reason") or "",
                    data["fingerprint"],
                    int(data.get("attempts") or 0),
                    data.get("error") or "",
                    data.get("processed_at") or "",
                    json.dumps(data.get("item_ids") or []),
                    int(bool(data.get("corrected"))),
                ),
            )
            con.commit()
        finally:
            con.close()
        return self.get(event_id)  # type: ignore[return-value]

    def update(self, event_id: str, **fields) -> dict | None:
        if not fields:
            return self.get(event_id)
        sets = []
        args: list = []
        for key, value in fields.items():
            if key not in EVENT_COLUMNS or key == "id":
                raise ValueError(f"cannot update event field {key!r}")
            if key in JSON_COLUMNS:
                value = json.dumps(value if value is not None else ([] if key == "item_ids" else {}), ensure_ascii=False)
            elif key == "corrected":
                value = int(bool(value))
            sets.append(f"{key} = ?")
            args.append(value)
        args.append(event_id)
        con = self.store._con()
        try:
            cur = con.execute(f"UPDATE capture_events SET {', '.join(sets)} WHERE id = ?", args)
            con.commit()
            if cur.rowcount == 0:
                return None
        finally:
            con.close()
        return self.get(event_id)

    def delete(self, event_id: str) -> bool:
        con = self.store._con()
        try:
            cur = con.execute("DELETE FROM capture_events WHERE id = ?", (event_id,))
            con.commit()
            return cur.rowcount > 0
        finally:
            con.close()

    def list(
        self,
        status: str | None = None,
        project: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[dict]:
        sql = "SELECT * FROM capture_events"
        clauses: list[str] = []
        args: list = []
        if status:
            if status == "inbox":
                status = "needs_review"
            clauses.append("status = ?")
            args.append(status)
        if project:
            proj = self.store.require_project(project)
            clauses.append("project_id = ?")
            args.append(proj["id"])
        if clauses:
            sql += " WHERE " + " AND ".join(clauses)
        sql += " ORDER BY captured_at DESC, id DESC LIMIT ? OFFSET ?"
        args.extend([max(1, int(limit)), max(0, int(offset))])
        con = self.store._con()
        try:
            return [self._row(r) for r in con.execute(sql, args).fetchall()]
        finally:
            con.close()

    def inbox(self, limit: int = 50) -> list[dict]:
        return self.list(status="needs_review", limit=limit)

    def pending(self, limit: int = 50) -> list[dict]:
        con = self.store._con()
        try:
            rows = con.execute(
                """SELECT * FROM capture_events
                   WHERE status = 'pending' OR (status = 'failed' AND attempts < 3)
                   ORDER BY captured_at ASC LIMIT ?""",
                (max(1, int(limit)),),
            ).fetchall()
            return [self._row(r) for r in rows]
        finally:
            con.close()

    def counts(self) -> dict[str, int]:
        con = self.store._con()
        try:
            rows = con.execute("SELECT status, COUNT(*) AS n FROM capture_events GROUP BY status").fetchall()
            out = {r["status"]: int(r["n"]) for r in rows}
            out["total"] = sum(out.values())
            return out
        finally:
            con.close()

    # -------------------------------------------------------------- embeddings
    def save_embedding(self, event_id: str, model: str, vec: list[float]) -> None:
        blob, norm = pack_vector(vec)
        con = self.store._con()
        try:
            con.execute(
                """INSERT INTO event_embeddings (event_id, model, dim, norm, vector)
                   VALUES (?,?,?,?,?)
                   ON CONFLICT(event_id) DO UPDATE SET
                     model=excluded.model, dim=excluded.dim, norm=excluded.norm, vector=excluded.vector""",
                (event_id, model, len(vec), norm, blob),
            )
            con.commit()
        finally:
            con.close()

    def get_embedding(self, event_id: str) -> list[float] | None:
        con = self.store._con()
        try:
            row = con.execute(
                "SELECT vector FROM event_embeddings WHERE event_id = ?", (event_id,)
            ).fetchone()
            return unpack_vector(row["vector"]) if row else None
        finally:
            con.close()

    # ---------------------------------------------------------------- feedback
    def add_feedback(self, event_id: str | None, text: str, project_id: str, previous_project_id: str = "") -> dict:
        fb_id = _new_id("fbk")
        now = _now()
        con = self.store._con()
        try:
            con.execute(
                """INSERT INTO classification_feedback
                   (id, event_id, text, project_id, previous_project_id, created_at)
                   VALUES (?,?,?,?,?,?)""",
                (fb_id, event_id, (text or "")[:6000], project_id, previous_project_id or "", now),
            )
            con.commit()
        finally:
            con.close()
        return {
            "id": fb_id,
            "event_id": event_id,
            "text": (text or "")[:6000],
            "project_id": project_id,
            "previous_project_id": previous_project_id or "",
            "created_at": now,
        }

    def list_feedback(self, project_id: str | None = None) -> list[dict]:
        con = self.store._con()
        try:
            if project_id:
                rows = con.execute(
                    "SELECT * FROM classification_feedback WHERE project_id = ? ORDER BY created_at ASC",
                    (project_id,),
                ).fetchall()
            else:
                rows = con.execute(
                    "SELECT * FROM classification_feedback ORDER BY created_at ASC"
                ).fetchall()
            return [dict(r) for r in rows]
        finally:
            con.close()
