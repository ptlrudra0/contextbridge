"""Capture pipeline: privacy checks, raw event storage, classification, curation.

Flow for one automatic capture (browser page, YouTube transcript, AI chat):

1. settings policy (pause, per-source switch)
2. URL privacy check (login/payment/secret sites, excluded domains)
3. secret redaction
4. fingerprint deduplication
5. raw event stored in ``capture_events`` (history is never discarded)
6. embedding + automatic project classification (low confidence -> inbox)
7. relevance check, deterministic extraction
8. curation: duplicates corroborated, contradictions detected, authoritative
   new decisions supersede older memory (AI suggestions never do)

Manual saves (MCP, CLI, dashboard) enter the same pipeline as explicitly
assigned events, so they also get provenance and duplicate protection.
"""

from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timezone
from typing import Any

from . import extract as extract_mod
from .classify import ProjectClassifier, event_text_for_embedding
from .events import EventRepository
from .privacy import canonical_url, check_url, redact_object, redact_secrets, sanitize_excerpt
from .relevance import assess_relevance, source_category
from .relations import curate_candidate
from .textutil import clean_text, utc_now
from .vectors import embed_one

LOW_VALUE_KINDS = {"page_visit", "visit", "activity", "app_activity"}

_KIND_ALIASES = {
    "webpage": "web_page",
    "page": "web_page",
    "web": "web_page",
    "youtube": "youtube_video",
    "video": "youtube_video",
    "chat": "ai_conversation",
    "conversation": "ai_conversation",
    "ai": "ai_conversation",
    "ai_chat": "ai_conversation",
    "manual": "note",
    "text": "note",
    "clip": "selection",
}


def _normalize_kind(value: str | None) -> str:
    raw = (value or "").strip().lower()
    if not raw:
        return ""
    return _KIND_ALIASES.get(raw, raw)


def _resolve_time(value: Any) -> str:
    if not value:
        return utc_now()
    text = str(value).strip()
    if not text:
        return utc_now()
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc).isoformat(timespec="seconds")
    except ValueError:
        return utc_now()


def _content_from_payload(payload: dict) -> str:
    content = payload.get("content")
    if isinstance(content, list):
        content = "\n".join(str(c.get("text", c)) if isinstance(c, dict) else str(c) for c in content)
    content = clean_text(content or "", limit=60000)
    meta = payload.get("metadata") if isinstance(payload.get("metadata"), dict) else {}
    if not content:
        turns = meta.get("turns")
        if isinstance(turns, list) and turns:
            lines: list[str] = []
            for turn in turns[:80]:
                if not isinstance(turn, dict):
                    continue
                role = str(turn.get("role") or turn.get("author") or "assistant")
                if role in ("system", "developer", "tool"):
                    continue
                text = turn.get("text") or turn.get("content") or ""
                if isinstance(text, list):
                    text = " ".join(str(t.get("text", t)) if isinstance(t, dict) else str(t) for t in text)
                text = clean_text(str(text), limit=8000)
                if text:
                    lines.append(f"{role}: {text}")
            content = clean_text("\n".join(lines), limit=60000)
    if not content:
        segments = meta.get("segments")
        if isinstance(segments, list) and segments:
            parts: list[str] = []
            for seg in segments[:400]:
                if not isinstance(seg, dict):
                    continue
                text = clean_text(str(seg.get("text") or seg.get("content") or ""), limit=2000)
                if not text:
                    continue
                stamp = seg.get("t", seg.get("start", ""))
                parts.append(f"[{stamp}] {text}" if stamp not in (None, "") else text)
            content = clean_text("\n".join(parts), limit=60000)
    if not content and meta.get("transcript"):
        content = clean_text(str(meta["transcript"]), limit=60000)
    return content


def _decision_signal(event: dict) -> str:
    """Small prompt-like signal when the user explicitly confirms/edits memory."""
    meta = event.get("metadata") or {}
    if isinstance(meta, dict):
        return str(meta.get("kind") or meta.get("item_kind") or "")
    return ""


def make_fingerprint(data: dict, content: str) -> str:
    """Stable fingerprint for deduplicating re-sends of the same capture."""
    source_kind = _normalize_kind(data.get("source_kind"))
    url = canonical_url(data.get("url") or "") if data.get("url") else ""
    meta = data.get("metadata") if isinstance(data.get("metadata"), dict) else {}
    parts: list[Any] = [
        source_kind,
        data.get("source") or "",
        url,
        (data.get("title") or "").strip().lower(),
        hashlib.sha256(content.encode("utf-8", "replace")).hexdigest() if content else "",
        data.get("requested_project_id") or "",
    ]
    if isinstance(meta.get("turns"), list):
        turn_sig = "|".join(
            f"{t.get('role', '')}:{str(t.get('text') or t.get('content') or '')[:400]}"
            for t in meta["turns"][:40]
            if isinstance(t, dict)
        )
        parts.append(hashlib.sha256(turn_sig.encode("utf-8", "replace")).hexdigest())
    if source_kind in LOW_VALUE_KINDS:
        # Page visits / app activity are deduped per day; real captures forever
        # (until their content changes).
        parts.append((data.get("occurred_at") or data.get("captured_at") or utc_now())[:10])
    raw = "|".join(str(p) for p in parts)
    return "fp_" + hashlib.sha256(raw.encode("utf-8", "replace")).hexdigest()[:40]


def _rejected(reason: str) -> dict:
    return {
        "accepted": False,
        "duplicate": False,
        "reason": reason,
        "event": None,
        "items": [],
        "status": "rejected",
    }


def _items_for_event(store, event: dict | None) -> list[dict]:
    if not event:
        return []
    out: list[dict] = []
    for item_id in event.get("item_ids") or []:
        item = store.get_item(item_id)
        if item:
            out.append(item)
    return out


def ingest(store, payload: dict, process: bool = True) -> dict:
    """Accept one capture from an extension, importer, CLI or API.

    Returns ``{"accepted", "duplicate", "reason", "event", "items", "status"}``.
    Rejected captures (paused, excluded site, empty) are not stored at all.
    """
    if not isinstance(payload, dict):
        return _rejected("payload must be a JSON object")
    settings = store.get_settings()
    repo = EventRepository(store)

    source = str(payload.get("source") or "api").strip().lower()[:40] or "api"
    source_kind = _normalize_kind(payload.get("source_kind") or payload.get("kind"))
    if not source_kind:
        if source in ("chrome-extension", "browser", "extension", "web"):
            source_kind = "web_page"
        elif source in ("youtube",):
            source_kind = "youtube_video"
        elif source in ("chatgpt", "claude", "gemini", "openai", "anthropic"):
            source_kind = "ai_conversation"
        else:
            source_kind = "web_page"

    url = str(payload.get("url") or "").strip()[:4000]
    title = clean_text(str(payload.get("title") or ""), limit=400)
    raw_meta = payload.get("metadata")
    metadata: dict = dict(raw_meta) if isinstance(raw_meta, dict) else {}
    raw_ctx = payload.get("context")
    context: dict = dict(raw_ctx) if isinstance(raw_ctx, dict) else {}
    content = _content_from_payload({**payload, "metadata": metadata})
    if not title and content:
        first_line = next((line for line in content.splitlines() if line.strip()), "")
        title = extract_mod.make_title(first_line, 160)
    # Normalise aliases stored in metadata too.
    metadata.setdefault("source_app", metadata.get("source_app") or payload.get("source_app") or source)
    if payload.get("source_app"):
        metadata["source_app"] = payload["source_app"]

    occurred_at = _resolve_time(payload.get("occurred_at"))
    captured_at = _resolve_time(payload.get("captured_at"))

    requested_project = str(payload.get("requested_project_id") or "").strip()
    project_record = None
    if requested_project:
        project_record = store.get_project(requested_project)
        if not project_record:
            raise ValueError(f"unknown project {requested_project!r}")
        requested_project = project_record["id"]

    category = source_category(
        {"source": source, "source_kind": source_kind, "metadata": metadata}
    )
    manual_requested = bool(
        payload.get("manual") is True
        or metadata.get("manual_capture") is True
        or (isinstance(context, dict) and context.get("manual") is True)
    )
    if manual_requested:
        metadata["manual_capture"] = True
    if category != "manual" and not manual_requested:
        if settings.get("capture_paused"):
            return _rejected("capture is paused")
        if not settings.get("sources", {}).get(category, True):
            return _rejected(f"source category '{category}' is disabled in settings")
        if url:
            allowed, reason = check_url(url, settings.get("excluded_domains") or [])
            if not allowed:
                return _rejected(f"blocked by privacy policy: {reason}")
    elif url:
        # Explicit captures bypass pause/source switches/excluded domains but
        # never sign-in, payment, password-manager or invalid-scheme URLs.
        allowed, reason = check_url(url, ())
        if not allowed:
            return _rejected(f"blocked by privacy policy: {reason}")

    # Secret redaction happens before persistence, including metadata/context.
    redactions = 0
    if settings.get("redact_secrets", True):
        title, n = redact_secrets(title)
        redactions += n
        content, n = redact_secrets(content)
        redactions += n
        metadata = redact_object(metadata)
        context = redact_object(context)
        if redactions:
            metadata["redactions"] = redactions

    has_payload = bool(
        content
        or title
        or metadata.get("turns")
        or metadata.get("segments")
        or metadata.get("transcript")
    )
    if not has_payload:
        return _rejected("empty capture: nothing to store")

    fingerprint = make_fingerprint(
        {
            "source": source,
            "source_kind": source_kind,
            "url": url,
            "title": title,
            "requested_project_id": requested_project,
            "occurred_at": occurred_at,
            "captured_at": captured_at,
            "metadata": metadata,
        },
        content,
    )
    existing = repo.get_by_fingerprint(fingerprint)
    if existing:
        items = _items_for_event(store, existing)
        return {
            "accepted": True,
            "duplicate": True,
            "reason": "duplicate capture already recorded",
            "event": existing,
            "items": items,
            "status": existing["status"],
        }

    try:
        event = repo.create(
            {
                "source": source,
                "source_kind": source_kind,
                "url": url,
                "title": title,
                "content": content,
                "metadata": metadata,
                "context": context,
                "occurred_at": occurred_at,
                "captured_at": captured_at,
                "requested_project_id": requested_project,
                "project_id": None,
                "status": "pending",
                "fingerprint": fingerprint,
            }
        )
    except Exception as exc:
        if "UNIQUE" in str(exc):
            existing = repo.get_by_fingerprint(fingerprint)
            if existing:
                return {
                    "accepted": True,
                    "duplicate": True,
                    "reason": "duplicate capture already recorded",
                    "event": existing,
                    "items": _items_for_event(store, existing),
                    "status": existing["status"],
                }
        raise

    result = {
        "accepted": True,
        "duplicate": False,
        "reason": "",
        "event": event,
        "items": [],
        "status": event["status"],
    }
    if process:
        processed = process_event(store, event["id"])
        result["event"] = processed.get("event") or event
        result["items"] = processed.get("items") or []
        result["status"] = result["event"]["status"]
        result["reason"] = processed.get("reason") or result["event"].get("classification_reason") or ""
        if processed.get("error"):
            result["reason"] = processed["error"]
    return result


def _append_reason(reason: str, extra: str) -> str:
    reason = (reason or "").strip()
    extra = (extra or "").strip()
    if not extra:
        return reason
    if not reason:
        return extra
    return f"{reason}; {extra}"


def process_event(store, event_id: str, project_override: str | None = None) -> dict:
    """Classify one stored raw event and curate its memories."""
    repo = EventRepository(store)
    event = repo.get(event_id)
    if not event:
        raise ValueError(f"unknown event {event_id!r}")
    if event["status"] == "processed" and not project_override:
        return {"event": event, "items": _items_for_event(store, event), "reason": event.get("classification_reason") or ""}

    attempts = int(event.get("attempts") or 0) + 1
    try:
        settings = store.get_settings()
        category = source_category(event)
        classifier = ProjectClassifier(store)
        event_vec = embed_one(store.embedder, event_text_for_embedding(event) or event.get("title") or event.get("content") or "")
        repo.save_embedding(event_id, store.embedder.name, event_vec)

        override = None
        if project_override:
            override = store.get_project(project_override)
            if not override:
                raise ValueError(f"unknown project {project_override!r}")
        explicit = override is not None
        if override is None and event.get("requested_project_id"):
            found = store.get_project(event["requested_project_id"])
            if found:
                override = found
                explicit = True

        reason = ""
        confidence = 0.0
        relevance = 0.0
        classification_scores: dict = {}
        if override is not None:
            project = override
            confidence = 1.0
            relevance = 1.0
            reason = f"explicitly assigned to project {project['name']}"
        else:
            result = classifier.classify(event, event_vec, category)
            classification_scores = result.get("scores") or {}
            if result.get("inbox"):
                score = float(result.get("confidence") or 0.0)
                reason = result.get("reason") or "low confidence classification"
                existing_meta = event.get("metadata") if isinstance(event.get("metadata"), dict) else {}
                updated = repo.update(
                    event_id,
                    status="needs_review",
                    project_id=None,
                    relevance=round(score, 4),
                    confidence=round(score, 4),
                    classification_reason=reason,
                    attempts=attempts,
                    error="",
                    metadata={
                        **existing_meta,
                        "suggested_project": result.get("suggested_project"),
                        "classification_scores": classification_scores,
                    },
                )
                return {
                    "event": updated,
                    "items": [],
                    "reason": reason,
                    "classified": result,
                }
            project = store.require_project(result["project_id"])
            confidence = float(result.get("confidence") or 0.0)
            relevance = assess_relevance(store, event, project, event_vec, classifier)
            reason = result.get("reason") or f"assigned to {project['name']}"

        source_kind = (event.get("source_kind") or "").lower()
        content_len = len(event.get("content") or "")
        meta = event.get("metadata") or {}
        low_value = source_kind in LOW_VALUE_KINDS or (
            content_len < 80
            and not (isinstance(meta, dict) and (meta.get("turns") or meta.get("segments") or meta.get("transcript")))
        )
        threshold = float(settings.get("relevance_threshold", 0.33))
        if not explicit and low_value and relevance < threshold:
            reason = _append_reason(reason, f"filtered: relevance {relevance:.2f} below threshold {threshold:.2f}")
            updated = repo.update(
                event_id,
                status="filtered",
                project_id=project["id"],
                relevance=round(relevance, 4),
                confidence=round(confidence, 4),
                classification_reason=reason,
                attempts=attempts,
                error="",
                processed_at=utc_now(),
            )
            return {"event": updated, "items": [], "reason": reason}

        candidates = extract_mod.extract_candidates(event)
        if not candidates:
            status = "processed"
            reason = _append_reason(reason, "no extractable memory; raw event kept")
            updated = repo.update(
                event_id,
                status=status,
                project_id=project["id"],
                relevance=round(relevance, 4),
                confidence=round(confidence, 4),
                classification_reason=reason,
                attempts=attempts,
                error="",
                processed_at=utc_now(),
                item_ids=[],
            )
            return {"event": updated, "items": [], "reason": reason}

        created = 0
        corroborated = 0
        item_ids: list[str] = []
        items: list[dict] = []
        errors: list[str] = []
        actions: list[dict] = []
        for candidate in candidates[:6]:
            try:
                curated = curate_candidate(store, project, event, candidate)
            except Exception as exc:  # one bad candidate should not lose the rest
                errors.append(f"{type(exc).__name__}: {exc}")
                continue
            item = curated.get("item")
            if not item:
                continue
            actions.append({"action": curated.get("action"), "item_id": item.get("id")})
            if curated.get("action") == "created":
                created += 1
            else:
                corroborated += 1
            if item["id"] not in item_ids:
                item_ids.append(item["id"])
                items.append(item)
        if errors and not items:
            raise RuntimeError("; ".join(errors[:2]))

        reason = _append_reason(reason, f"relevance {relevance:.2f}")
        reason = _append_reason(reason, f"{created} created, {corroborated} corroborated")
        if errors:
            reason = _append_reason(reason, f"{len(errors)} candidate(s) skipped")
        updated = repo.update(
            event_id,
            status="processed",
            project_id=project["id"],
            relevance=round(relevance, 4),
            confidence=round(confidence, 4),
            classification_reason=reason,
            attempts=attempts,
            error="",
            processed_at=utc_now(),
            item_ids=item_ids,
            metadata={**(meta if isinstance(meta, dict) else {}), "classification_scores": classification_scores},
        )
        return {
            "event": updated,
            "items": items,
            "reason": reason,
            "actions": actions,
            "items_created": created,
            "corroborated": corroborated,
        }
    except Exception as exc:
        updated = repo.update(
            event_id,
            status="failed",
            attempts=attempts,
            error=f"{type(exc).__name__}: {str(exc)[:400]}",
            relevance=round(float(event.get("relevance") or 0), 4),
            confidence=round(float(event.get("confidence") or 0), 4),
        )
        return {
            "event": updated,
            "items": [],
            "reason": f"processing failed: {exc}",
            "error": f"{type(exc).__name__}: {exc}",
        }


def process_pending(store, limit: int = 50) -> list[dict]:
    """Retry pending and failed events (failed events stop after 3 attempts)."""
    repo = EventRepository(store)
    results: list[dict] = []
    for event in repo.pending(limit=limit):
        result = process_event(store, event["id"])
        results.append(
            {
                "event_id": event["id"],
                "status": (result.get("event") or {}).get("status"),
                "items": len(result.get("items") or []),
                "reason": result.get("reason") or result.get("error") or "",
            }
        )
    return results


def save_manual(
    store,
    project: str,
    title: str,
    body: str,
    kind: str = "note",
    tags: Any = None,
    status: str | None = None,
    source: str = "mcp",
    source_app: str = "",
    url: str = "",
    occurred_at: str | None = None,
    metadata: dict | None = None,
) -> dict:
    """Explicitly save one memory item via the pipeline (provenance + dedupe)."""
    title = (title or "").strip()
    body = (body or "").strip()
    if not title:
        raise ValueError("title is required")
    if not body:
        raise ValueError("body is required")
    meta = dict(metadata or {})
    meta.update({"item_kind": kind or "note", "kind": kind or "note"})
    if status:
        meta["item_status"] = status
    if isinstance(tags, str):
        tag_list = [t.strip() for t in tags.split(",") if t.strip()]
    else:
        tag_list = [str(t).strip() for t in (tags or []) if str(t).strip()]
    if tag_list:
        meta["tags"] = tag_list
    result = ingest(
        store,
        {
            "source": source,
            "source_kind": "note",
            "title": title,
            "content": body,
            "url": url,
            "source_app": source_app or source,
            "requested_project_id": project,
            "occurred_at": occurred_at or utc_now(),
            "metadata": meta,
        },
        process=True,
    )
    if not result.get("accepted"):
        raise ValueError(result.get("reason") or "capture rejected")
    if result.get("duplicate") and result.get("status") not in ("processed",):
        processed = process_event(store, result["event"]["id"])
        result["items"] = processed.get("items") or []
    items = result.get("items") or []
    if items:
        return items[0]
    # A duplicate save whose event exists but has no items (e.g. dismissed):
    # reprocess it once so the user's explicit save is honoured.
    if result.get("event"):
        processed = process_event(store, result["event"]["id"], project_override=project)
        if processed.get("items"):
            return processed["items"][0]
    event = result.get("event") or {}
    reason = result.get("reason") or event.get("classification_reason") or event.get("error") or "save failed"
    raise RuntimeError(f"could not save memory: {reason}")


def _feedback_text(event: dict) -> str:
    parts = [event.get("title") or ""]
    content = event.get("content") or ""
    meta = event.get("metadata") or {}
    if not content and isinstance(meta, dict):
        if meta.get("transcript"):
            content = str(meta["transcript"])
        elif meta.get("turns"):
            content = "\n".join(
                str(t.get("text") or t.get("content") or "")
                for t in meta["turns"][:20]
                if isinstance(t, dict)
            )
    if content:
        parts.append(content)
    if event.get("url"):
        parts.append(str(event["url"]))
    return clean_text("\n".join(p for p in parts if p), limit=5000)


def classify_event(
    store,
    event_id: str,
    project: str | None,
    learn: bool = True,
    note: str = "",
) -> dict:
    """User correction: file an inbox event into a project, or dismiss it.

    Corrections are stored as classification feedback so future automatic
    classification favours the same decision for similar content.
    """
    repo = EventRepository(store)
    event = repo.get(event_id)
    if not event:
        raise ValueError(f"unknown event {event_id!r}")
    previous_project_id = event.get("project_id") or ""

    if not project or str(project).strip().lower() in ("none", "dismiss", "ignore", "discard"):
        feedback_text = _feedback_text(event)
        updated = repo.update(
            event_id,
            status="filtered",
            project_id=None,
            classification_reason=_append_reason(event.get("classification_reason") or "", "dismissed by user"),
            corrected=1,
            processed_at=utc_now(),
        )
        # Feedback rows require a project; a dismissal has no destination, so
        # it is recorded only on the event itself.
        return {"event": updated, "items": [], "dismissed": True, "feedback": None, "note": note}

    target = store.require_project(project)
    old_items = _items_for_event(store, event)
    # If the event had already produced curated items in another project, move
    # is implemented as regenerate: delete derived items and curate again in
    # the target project so relations/dedup are recomputed correctly.
    if old_items:
        for item in old_items:
            store.delete_item(item["id"])
    feedback_text = _feedback_text(event)
    feedback = (
        repo.add_feedback(event_id, feedback_text, target["id"], previous_project_id)
        if learn
        else None
    )
    repo.update(
        event_id,
        requested_project_id=target["id"],
        corrected=1,
        status="pending",
        classification_reason="",
        error="",
        attempts=0,
        item_ids=[],
        processed_at="",
    )
    result = process_event(store, event_id, project_override=target["id"])
    return {
        "event": result.get("event"),
        "items": result.get("items") or [],
        "dismissed": False,
        "feedback": feedback,
        "note": note,
        "reason": result.get("reason") or "",
    }


def delete_event(store, event_id: str, delete_items: bool = True) -> dict:
    """Delete a raw event (privacy/right-to-be-forgotten) and optionally its items."""
    repo = EventRepository(store)
    event = repo.get(event_id)
    if not event:
        return {"deleted": False, "items_deleted": 0, "event_id": event_id}
    items = _items_for_event(store, event) if delete_items else []
    deleted_items = 0
    for item in items:
        if store.delete_item(item["id"]):
            deleted_items += 1
    if not delete_items:
        # Detach the event id from provenance; raw event itself is removed.
        con = store._con()
        try:
            con.execute("UPDATE item_sources SET event_id = NULL WHERE event_id = ?", (event_id,))
            con.execute("UPDATE items SET source_event_id = NULL WHERE source_event_id = ?", (event_id,))
            con.commit()
        finally:
            con.close()
    repo.delete(event_id)
    return {"deleted": True, "items_deleted": deleted_items, "event_id": event_id}


def list_inbox(store, limit: int = 50) -> list[dict]:
    return EventRepository(store).inbox(limit=limit)
