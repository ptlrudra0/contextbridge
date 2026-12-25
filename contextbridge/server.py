"""MCP server: exposes ContextBridge to any MCP client over stdio.

Run it directly (``python -m contextbridge.server``) or through the CLI
(``contextbridge mcp``). Clients such as Claude Desktop, Claude Code, Cursor,
Windsurf, VS Code and ChatGPT desktop MCP start this process themselves; see
``demo/claude_desktop_config.json`` and ``docs/MCP.md``.

Tools, resources and prompts all read the same SQLite database as the CLI and
dashboard. Project isolation is enforced in SQL before scoring, so a tool call
scoped to one project never sees another project's private memory.
"""

from __future__ import annotations

import json
import os
from typing import Any

try:  # mcp 2.x
    from mcp.server.mcpserver import MCPServer as _Server
except ImportError:  # mcp 1.x
    from mcp.server.fastmcp import FastMCP as _Server

from . import pipeline
from .events import EventRepository
from .store import Store

_INSTRUCTIONS = """ContextBridge is a project-aware memory layer.

Every curated memory item belongs to exactly one project. Searches run inside a
project and only see that project's items plus items another project has
explicitly shared in.

Start of a session:
  1. call list_projects, or read the resource contextbridge://projects
  2. call get_context_pack for the project you are working in (or read
     contextbridge://projects/{project}/memory)
  3. call get_project_status when you need confirmed decisions, unresolved
     questions, AI suggestions, possible ideas and contradictions side by side.

While working:
  - save explicit decisions, constraints, requirements, findings, completed
    implementations and open questions with save_context as they happen.
  - distinguish confirmed decisions from ideas, AI suggestions and questions.
    Use the `status` argument when the kind alone is ambiguous, e.g.
    status="ai_suggestion" for something the AI proposed but the user has not
    confirmed.
  - use ingest_activity for raw captures (web pages, YouTube videos, AI chats,
    notes). Raw events are kept as history; low-confidence captures land in the
    review inbox instead of being guessed into a project.
  - list_inbox shows captures waiting for a human decision. Only file or
    dismiss an inbox item when the user asks or confirms; classify_activity
    records the correction so future captures are classified better.
  - use search_context for targeted lookup inside one project.
  - use share_context only when the user explicitly asks for an item to be
    visible in another project; unshare_context removes that sharing.
  - use list_relations / get_project_status to surface duplicates,
    contradictions and superseded items before acting on old notes.

Privacy and data rights:
  - delete_context removes a curated item or a raw capture event when the user
    asks to forget something.
  - never invent project names, decisions or provenance. If context is missing,
    say so and ask the user."""

_GUIDE = """# ContextBridge guide

ContextBridge gives every project its own long-term memory so AI assistants do
not start from zero each session.

## Two layers of memory

1. **Raw capture events** (`capture_events`) — everything that was captured
   (web page, YouTube video, AI chat, manual note) with its source, URL,
   timestamps, fingerprint and classification result. History is preserved.
2. **Curated memory items** (`items`) — the decisions, constraints,
   requirements, findings, implementations, questions, ideas and notes that
   were extracted from captures or saved explicitly. Each item carries
   provenance, confidence and a status such as `confirmed_decision`,
   `sourced_finding`, `ai_suggestion`, `possible_idea` or
   `unresolved_question`.

## Statuses

- `confirmed_decision` — the user or team decided something
- `constraint` / `requirement` — limits and must-haves
- `sourced_finding` / `verified_discovery` — things learned from sources
- `completed_implementation` — work that is done
- `ai_suggestion` — proposed by an AI; never overrides a confirmed decision
- `possible_idea` — not decided yet
- `unresolved_question` — still open
- `user_note` / `activity` — notes and low-value history

## Isolation and sharing

Searches filter by project id in SQL before scoring. Sharing is explicit and
one-directional; `unshare_context` removes it.

## Privacy

Automatic capture can be paused, each source can be turned off, domains can be
excluded, secrets are redacted before storage and sensitive pages (login,
payment, password managers) are never captured. Nothing is uploaded anywhere
unless you configure an optional cloud sync target.
"""


def _brief_event(event: dict) -> dict:
    meta = event.get("metadata") if isinstance(event.get("metadata"), dict) else {}
    content = event.get("content") or ""
    return {
        "id": event.get("id"),
        "status": event.get("status"),
        "source": event.get("source"),
        "source_kind": event.get("source_kind"),
        "url": event.get("url") or "",
        "title": event.get("title") or "",
        "excerpt": " ".join(content.split())[:600],
        "occurred_at": event.get("occurred_at") or "",
        "captured_at": event.get("captured_at") or "",
        "confidence": event.get("confidence"),
        "relevance": event.get("relevance"),
        "classification_reason": event.get("classification_reason") or "",
        "suggested_project": meta.get("suggested_project"),
        "classification_scores": meta.get("classification_scores") or {},
    }


def _brief_item(item: dict) -> dict:
    return {
        "id": item.get("id"),
        "title": item.get("title"),
        "kind": item.get("kind"),
        "status": item.get("status"),
        "confidence": item.get("confidence"),
        "source_url": item.get("source_url") or "",
        "source_app": item.get("source_app") or "",
        "occurred_at": item.get("occurred_at") or "",
    }


def _memory_markdown(store: Store, project: str) -> str:
    status = store.project_status(project)
    proj = status["project"]
    lines = [f"# {proj['name']}", ""]
    if proj.get("description"):
        lines += [proj["description"], ""]
    if proj.get("keywords"):
        lines += [f"Keywords: {', '.join(proj['keywords'])}", ""]
    counts = status["counts"]
    lines += [
        f"Active items: {counts['items_active']} · superseded: {counts['items_superseded']} · "
        f"conflicts: {counts['conflicts']} · inbox: {counts['inbox']} · pending: {counts['pending']}",
        "",
    ]
    items = store.project_items(proj["id"], include_shared=False, include_superseded=False)
    if not items:
        lines += ["_No curated memory yet._", ""]
    groups = [
        ("Confirmed decisions / constraints / requirements",
         {"confirmed_decision", "constraint", "requirement"}),
        ("Verified findings and discoveries", {"sourced_finding", "verified_discovery"}),
        ("Completed implementations", {"completed_implementation"}),
        ("Unresolved questions", {"unresolved_question"}),
        ("Possible ideas", {"possible_idea"}),
        ("AI suggestions (not confirmed)", {"ai_suggestion"}),
        ("Notes and activity", {"user_note", "activity"}),
    ]
    seen: set[str] = set()
    for heading, statuses in groups:
        rows = [it for it in items if (it.get("status") or "user_note") in statuses]
        if not rows:
            continue
        lines += [f"## {heading}", ""]
        for it in rows:
            seen.add(it["id"])
            origin = it.get("source_url") or it.get("source_app") or "manual"
            lines.append(
                f"- **{it['title']}** (`{it['id']}`, {it.get('kind')}, confidence "
                f"{float(it.get('confidence') or 0):.2f}, source: {origin})"
            )
            body = " ".join((it.get("body") or "").split())
            if body:
                lines.append(f"  {body[:500]}")
        lines.append("")
    rest = [it for it in items if it["id"] not in seen]
    if rest:
        lines += ["## Other items", ""]
        for it in rest:
            lines.append(f"- **{it['title']}** (`{it['id']}`, {it.get('kind')}, {it.get('status')})")
        lines.append("")
    conflicts = status.get("conflicts") or []
    if conflicts:
        lines += ["## Conflicts to resolve", ""]
        for rel in conflicts:
            lines.append(
                f"- {rel.get('from_title')} (`{rel.get('from_item_id')}`) contradicts "
                f"{rel.get('to_title')} (`{rel.get('to_item_id')}`): {rel.get('note') or ''}"
            )
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def _timeline_markdown(store: Store, project: str) -> str:
    proj = store.require_project(project)
    events = EventRepository(store).list(project=proj["id"], limit=100)
    lines = [f"# {proj['name']} — recent captures", ""]
    if not events:
        lines.append("_No captures recorded for this project yet._")
        return "\n".join(lines) + "\n"
    for event in events:
        when = event.get("occurred_at") or event.get("captured_at") or ""
        title = event.get("title") or "(untitled)"
        lines.append(
            f"- {when} · [{event.get('status')}] **{title}** "
            f"({event.get('source_kind') or event.get('source')}, `{event.get('id')}`)"
        )
        if event.get("url"):
            lines.append(f"  {event['url']}")
        if event.get("classification_reason"):
            lines.append(f"  _{event['classification_reason']}_")
    return "\n".join(lines) + "\n"


def build_server(db_path: str | None = None) -> _Server:
    store = Store(db_path or os.environ.get("CONTEXTBRIDGE_DB"))
    mcp = _Server("ContextBridge", instructions=_INSTRUCTIONS)

    # ------------------------------------------------------------------ tools

    @mcp.tool()
    def list_projects() -> list[dict]:
        """List every project with how many items it holds and its share counts."""
        return store.list_projects()

    @mcp.tool()
    def create_project(
        name: str,
        description: str = "",
        keywords: str = "",
        auto_capture: bool = True,
        allowed_sources: str = "",
    ) -> dict:
        """Create a project. Memory is partitioned per project, so create one per piece of work.

        Args:
            name: short project name, unique
            description: what the project is about (used to route automatic captures)
            keywords: comma-separated project keywords (used to route automatic captures)
            auto_capture: whether automatic captures may be routed into this project
            allowed_sources: comma-separated source categories (web, youtube, ai_chat, manual); empty = all
        """
        return store.create_project(
            name,
            description,
            keywords=keywords or None,
            auto_capture=auto_capture,
            allowed_sources=allowed_sources or None,
        )

    @mcp.tool()
    def update_project(
        project: str,
        name: str | None = None,
        description: str | None = None,
        keywords: str | None = None,
        auto_capture: bool | None = None,
        allowed_sources: str | None = None,
    ) -> dict:
        """Update a project's name, description, keywords, auto-capture switch or allowed sources.

        Args:
            project: project name or id
            name: new project name (optional)
            description: new description (optional)
            keywords: comma-separated keywords; pass an empty string to clear (optional)
            auto_capture: True/False to enable or disable automatic capture
            allowed_sources: comma-separated categories (web, youtube, ai_chat, manual); "all" or "" clears
        """
        fields: dict[str, Any] = {}
        if name is not None:
            fields["name"] = name
        if description is not None:
            fields["description"] = description
        if keywords is not None:
            fields["keywords"] = keywords
        if auto_capture is not None:
            fields["auto_capture"] = auto_capture
        if allowed_sources is not None:
            cleaned = allowed_sources.strip()
            fields["allowed_sources"] = "" if cleaned.lower() in ("", "all", "*") else cleaned
        if not fields:
            return store.require_project(project)
        return store.update_project(project, **fields)

    @mcp.tool()
    def save_context(
        project: str,
        title: str,
        body: str,
        kind: str = "note",
        tags: str = "",
        status: str = "",
    ) -> dict:
        """Save one context item into a project as explicit, user-provided memory.

        Args:
            project: project name or id
            title: short label, e.g. "Chose SQLite over Postgres"
            body: the full context - the decision, the reason, the constraint
            kind: decision | constraint | requirement | finding | question | implementation | idea | note
            tags: comma-separated tags
            status: optional curated status override, e.g. confirmed_decision, ai_suggestion, possible_idea, unresolved_question, verified_discovery, completed_implementation
        """
        return pipeline.save_manual(
            store,
            project,
            title,
            body,
            kind=kind or "note",
            tags=tags,
            status=status or None,
            source="mcp",
            source_app="MCP client",
        )

    @mcp.tool()
    def search_context(project: str, query: str, limit: int = 5) -> list[dict]:
        """Semantic search inside one project. Never returns another project's items unless shared in."""
        return store.search(project, query, limit=limit)

    @mcp.tool()
    def get_context_pack(project: str, topic: str = "", limit: int = 8) -> str:
        """Return a markdown context pack for a session: the project's most relevant items.

        Call this when a session starts, with topic set to what the session is about.
        """
        return store.context_pack(project, topic or None, limit=limit)

    @mcp.tool()
    def get_project_status(project: str) -> dict:
        """Summarise a project: confirmed decisions, questions, ideas, AI suggestions, conflicts and capture counts."""
        return store.project_status(project)

    @mcp.tool()
    def list_relations(project: str = "", item_id: str = "", relation: str = "") -> list[dict]:
        """List item relations (duplicate, contradicts, supersedes, related, refines, supports), optionally filtered.

        Args:
            project: project name or id (optional)
            item_id: only relations touching this item (optional)
            relation: duplicate | contradicts | supersedes | related | refines | supports (optional)
        """
        return store.list_relations(project=project or None, item_id=item_id or None, relation=relation or None)

    @mcp.tool()
    def share_context(item_id: str, to_project: str, note: str = "") -> dict:
        """Explicitly share one item into another project. Only do this when the user asks."""
        return store.share_item(item_id, to_project, note)

    @mcp.tool()
    def unshare_context(item_id: str, to_project: str = "") -> dict:
        """Remove explicit sharing of an item (all shares, or only the share to one project)."""
        return store.unshare_item(item_id, to_project or None)

    @mcp.tool()
    def list_shares(project: str = "") -> list[dict]:
        """List explicit shares, optionally filtered to one project."""
        return store.list_shares(project or None)

    @mcp.tool()
    def ingest_activity(payload: dict[str, Any]) -> dict:
        """Store and process one raw capture event (web page, YouTube video, AI chat, selection or note).

        Args:
            payload: capture object with `source`, `source_kind`, optional `url`, `title`,
                `content` or `metadata.turns` / `metadata.segments`, and optional
                `requested_project_id`. Low-confidence captures are routed to the review inbox
                instead of being guessed into a project. Returns accepted/duplicate/status/items.
        """
        return pipeline.ingest(store, payload, process=True)

    @mcp.tool()
    def list_inbox(limit: int = 20) -> list[dict]:
        """List low-confidence captures waiting in the review inbox for a human project decision."""
        return [_brief_event(e) for e in pipeline.list_inbox(store, limit=limit)]

    @mcp.tool()
    def classify_activity(
        event_id: str,
        project: str = "",
        dismiss: bool = False,
        note: str = "",
    ) -> dict:
        """File a capture into a project or dismiss it, recording the correction to improve classification.

        Args:
            event_id: capture event id from list_inbox
            project: target project name or id (required unless dismiss=True)
            dismiss: True to dismiss the capture as not useful
            note: optional reason for the correction
        """
        if not dismiss and not project:
            raise ValueError("provide a project name/id to file the capture, or dismiss=True")
        result = pipeline.classify_event(
            store,
            event_id,
            None if dismiss else project,
            note=note,
        )
        event = result.get("event") or {}
        return {
            "event_id": event.get("id"),
            "status": event.get("status"),
            "project_id": event.get("project_id"),
            "classification_reason": event.get("classification_reason") or "",
            "dismissed": bool(result.get("dismissed")),
            "learned": bool(result.get("feedback")),
            "feedback_id": (result.get("feedback") or {}).get("id"),
            "items": [_brief_item(it) for it in (result.get("items") or [])],
        }

    @mcp.tool()
    def delete_context(item_id: str = "", event_id: str = "", delete_items: bool = True) -> dict:
        """Delete a curated item or a raw capture event (right to be forgotten).

        Args:
            item_id: curated item id to delete
            event_id: raw capture event id to delete; its derived items are deleted too unless delete_items=False
            delete_items: when deleting an event, also delete items derived from it (default True)
        """
        if not item_id and not event_id:
            raise ValueError("provide item_id or event_id to delete")
        out: dict[str, Any] = {"item_deleted": False, "event_deleted": False, "items_deleted": 0}
        if item_id:
            out["item_deleted"] = bool(store.delete_item(item_id))
            out["item_id"] = item_id
        if event_id:
            result = pipeline.delete_event(store, event_id, delete_items=delete_items)
            out["event_deleted"] = bool(result.get("deleted"))
            out["items_deleted"] += int(result.get("items_deleted") or 0)
            out["event_id"] = event_id
        out["deleted"] = bool(out["item_deleted"] or out["event_deleted"] or out["items_deleted"])
        return out

    # -------------------------------------------------------------- resources

    @mcp.resource("contextbridge://guide", mime_type="text/markdown")
    def guide() -> str:
        """Explain ContextBridge's memory model, statuses, isolation and privacy."""
        return _GUIDE

    @mcp.resource("contextbridge://projects", mime_type="application/json")
    def projects_resource() -> str:
        """All projects as JSON."""
        return json.dumps(store.list_projects(), ensure_ascii=False, indent=2)

    @mcp.resource("contextbridge://projects/{project}/memory", mime_type="text/markdown")
    def project_memory_resource(project: str) -> str:
        """Curated memory for one project (active items grouped by status, plus conflicts)."""
        return _memory_markdown(store, project)

    @mcp.resource("contextbridge://projects/{project}/timeline", mime_type="text/markdown")
    def project_timeline_resource(project: str) -> str:
        """Recent raw capture events for one project."""
        return _timeline_markdown(store, project)

    @mcp.resource("contextbridge://inbox", mime_type="application/json")
    def inbox_resource() -> str:
        """Low-confidence captures waiting for review, as JSON."""
        return json.dumps([_brief_event(e) for e in pipeline.list_inbox(store, limit=50)], ensure_ascii=False, indent=2)

    # ---------------------------------------------------------------- prompts

    @mcp.prompt()
    def start_project_session(project: str, topic: str = "") -> str:
        """Start a work session in a project with its current memory loaded."""
        pack = store.context_pack(project, topic or None, limit=8)
        status = store.project_status(project)
        conflicts = status.get("conflicts") or []
        lines = [
            f"You are starting a session on the ContextBridge project \"{project}\".",
            "Use the context below as background. Treat confirmed decisions as settled,",
            "AI suggestions and possible ideas as unconfirmed, and unresolved questions as open.",
            "Do not invent memory that is not in the context; if something is missing, ask.",
            "",
        ]
        if topic:
            lines += [f"Session topic: {topic}", ""]
        if conflicts:
            lines += ["Open conflicts to clarify with the user before deciding anything:", ""]
            for rel in conflicts[:5]:
                lines.append(f"- {rel.get('from_title')} contradicts {rel.get('to_title')}")
            lines.append("")
        lines += ["## Context pack", "", pack]
        return "\n".join(lines)

    @mcp.prompt()
    def capture_decision(project: str, decision: str, reason: str = "") -> str:
        """Turn a stated decision into a durable memory item saved in a project."""
        body = decision.strip()
        if reason.strip():
            body += f"\n\nReason: {reason.strip()}"
        lines = [
            f"The user confirmed a decision for project \"{project}\":",
            "",
            f"- Decision: {decision}",
        ]
        if reason:
            lines.append(f"- Reason: {reason}")
        lines += [
            "",
            "Save it with the save_context tool using kind=\"decision\" and status=\"confirmed_decision\".",
            "If an earlier item contradicts it, mention the contradiction and let the user confirm before",
            "changing or superseding anything.",
            "",
            "Suggested tool call:",
            f'  save_context(project="{project}", title={json.dumps(decision[:110])}, '
            f'body={json.dumps(body)}, kind="decision", status="confirmed_decision")',
        ]
        return "\n".join(lines)

    return mcp


def main() -> None:
    build_server().run("stdio")


if __name__ == "__main__":
    main()
