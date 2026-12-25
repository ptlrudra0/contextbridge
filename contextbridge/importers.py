"""Import existing AI chat exports into the normal capture pipeline.

Supported inputs:

* ChatGPT data export (``conversations.json``): list of conversations whose
  messages live in a node ``mapping`` tree ending at ``current_node``.
* Claude data export (``conversations.json``): list of conversations with
  ``chat_messages`` using ``sender: human|assistant``.
* A simple generic JSON list of ``{"title", "url", "turns": [{role, text}]}``.

Imported conversations become normal raw capture events, so they pass through
privacy filtering, automatic classification, extraction and curation exactly
like live captures. Nothing is classified by the importer itself.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any

from . import pipeline
from .textutil import clean_text

MAX_TURNS = 200
MAX_TURN_CHARS = 8000


def _iso_from_unix(value: Any) -> str:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return ""
    if number <= 0:
        return ""
    return datetime.fromtimestamp(number, tz=timezone.utc).isoformat(timespec="seconds")


def _iso_from_value(value: Any) -> str:
    if value in (None, ""):
        return ""
    if isinstance(value, (int, float)):
        return _iso_from_unix(value)
    text = str(value).strip()
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc).isoformat(timespec="seconds")
    except ValueError:
        return ""


def load_maybe_json(value: Any) -> Any:
    """Accept a path, JSON string, or already-parsed object."""
    if isinstance(value, (dict, list)):
        return value
    text = str(value or "").strip()
    if not text:
        return []
    if text.startswith("{") or text.startswith("[") or text.startswith("\ufeff"):
        return json.loads(text.lstrip("\ufeff"))
    with open(text, "r", encoding="utf-8") as handle:
        return json.load(handle)


def _chatgpt_text(message: dict) -> str:
    content = message.get("content")
    if not isinstance(content, dict):
        return clean_text(str(content or ""))
    parts = content.get("parts")
    pieces: list[str] = []
    if isinstance(parts, list):
        for part in parts:
            if isinstance(part, str):
                pieces.append(part)
            elif isinstance(part, dict):
                if isinstance(part.get("text"), str):
                    pieces.append(part["text"])
                elif isinstance(part.get("content"), str):
                    pieces.append(part["content"])
    if not pieces and isinstance(content.get("text"), str):
        pieces.append(content["text"])
    return clean_text("\n".join(p for p in pieces if p and str(p).strip()), limit=MAX_TURN_CHARS)


def parse_chatgpt_conversation(conv: dict) -> dict | None:
    """Convert one ChatGPT export conversation into a capture payload."""
    if not isinstance(conv, dict):
        return None
    mapping = conv.get("mapping")
    turns: list[dict] = []
    if isinstance(mapping, dict) and mapping:
        node_id = conv.get("current_node")
        if node_id not in mapping:
            # Pick the newest leaf if current_node is missing or stale.
            leaves = []
            for key, node in mapping.items():
                if isinstance(node, dict) and not node.get("children"):
                    msg = node.get("message") or {}
                    leaves.append((float(msg.get("create_time") or 0), key))
            leaves.sort()
            node_id = leaves[-1][1] if leaves else next(iter(mapping))
        nodes: list[dict] = []
        seen: set[str] = set()
        while node_id and node_id in mapping and node_id not in seen:
            seen.add(node_id)
            node = mapping.get(node_id) or {}
            nodes.append(node)
            node_id = node.get("parent")
        nodes.reverse()
        for node in nodes:
            message = node.get("message")
            if not isinstance(message, dict):
                continue
            author = message.get("author") or {}
            role = str(author.get("role") or "").lower()
            if role not in ("user", "assistant"):
                continue
            text = _chatgpt_text(message)
            if not text:
                continue
            turns.append({"role": role, "text": text[:MAX_TURN_CHARS]})
    if not turns:
        # Some flattened exports have a plain messages list.
        raw_messages = conv.get("messages") or conv.get("turns") or []
        if isinstance(raw_messages, list):
            for msg in raw_messages:
                if not isinstance(msg, dict):
                    continue
                author = msg.get("author")
                author_role = author.get("role") if isinstance(author, dict) else author
                role = str(msg.get("role") or author_role or "").lower()
                if role not in ("user", "assistant"):
                    continue
                text = _chatgpt_text(msg) if "content" in msg and isinstance(msg.get("content"), dict) else clean_text(
                    str(msg.get("text") or msg.get("content") or ""), limit=MAX_TURN_CHARS
                )
                if text:
                    turns.append({"role": role, "text": text[:MAX_TURN_CHARS]})
    if not turns:
        return None
    turns = turns[:MAX_TURNS]
    conv_id = str(conv.get("id") or conv.get("conversation_id") or "").strip()
    title = clean_text(str(conv.get("title") or "ChatGPT conversation"), limit=300)
    created = _iso_from_value(conv.get("create_time")) or _iso_from_value(conv.get("update_time"))
    return {
        "source": "chatgpt",
        "source_kind": "ai_conversation",
        "url": f"https://chatgpt.com/c/{conv_id}" if conv_id else "",
        "title": title,
        "metadata": {
            "turns": turns,
            "source_app": "chatgpt",
            "imported_from": "chatgpt_export",
            "conversation_id": conv_id,
            "turn_count": len(turns),
        },
        "occurred_at": created,
    }


def parse_claude_conversation(conv: dict) -> dict | None:
    """Convert one Claude export conversation into a capture payload."""
    if not isinstance(conv, dict):
        return None
    raw_messages = conv.get("chat_messages") or conv.get("messages") or []
    turns: list[dict] = []
    if isinstance(raw_messages, list):
        for msg in raw_messages:
            if not isinstance(msg, dict):
                continue
            sender = str(msg.get("sender") or msg.get("role") or "").lower()
            if sender in ("human", "user"):
                role = "user"
            elif sender in ("assistant", "ai", "claude"):
                role = "assistant"
            else:
                continue
            text = msg.get("text")
            if not text:
                content = msg.get("content")
                if isinstance(content, list):
                    text = "\n".join(
                        str(part.get("text") or "") if isinstance(part, dict) else str(part)
                        for part in content
                    )
                elif isinstance(content, str):
                    text = content
            text = clean_text(str(text or ""), limit=MAX_TURN_CHARS)
            if not text:
                continue
            turns.append({"role": role, "text": text[:MAX_TURN_CHARS]})
    if not turns:
        return None
    turns = turns[:MAX_TURNS]
    conv_id = str(conv.get("uuid") or conv.get("id") or "").strip()
    title = clean_text(str(conv.get("name") or conv.get("title") or "Claude conversation"), limit=300)
    created = _iso_from_value(conv.get("created_at")) or _iso_from_value(conv.get("updated_at"))
    return {
        "source": "claude",
        "source_kind": "ai_conversation",
        "url": f"https://claude.ai/chat/{conv_id}" if conv_id else "",
        "title": title,
        "metadata": {
            "turns": turns,
            "source_app": "claude",
            "imported_from": "claude_export",
            "conversation_id": conv_id,
            "turn_count": len(turns),
        },
        "occurred_at": created,
    }


def _generic_conversation(conv: dict, source: str = "ai_import") -> dict | None:
    raw_messages = conv.get("turns") or conv.get("messages") or conv.get("chat_messages") or []
    if isinstance(raw_messages, list):
        turns = []
        for msg in raw_messages:
            if not isinstance(msg, dict):
                continue
            role = str(msg.get("role") or msg.get("sender") or msg.get("author") or "").lower()
            if role in ("human", "user", "me"):
                role = "user"
            elif role in ("assistant", "ai", "model", "bot", "claude", "chatgpt", "gemini"):
                role = "assistant"
            else:
                continue
            text = msg.get("text") or msg.get("content") or ""
            if isinstance(text, list):
                text = "\n".join(str(p.get("text") or "") if isinstance(p, dict) else str(p) for p in text)
            text = clean_text(str(text or ""), limit=MAX_TURN_CHARS)
            if text:
                turns.append({"role": role, "text": text})
        if turns:
            return {
                "source": source,
                "source_kind": "ai_conversation",
                "url": str(conv.get("url") or ""),
                "title": clean_text(str(conv.get("title") or conv.get("name") or "Imported conversation"), limit=300),
                "metadata": {
                    "turns": turns[:MAX_TURNS],
                    "source_app": source,
                    "imported_from": "generic_json",
                },
                "occurred_at": _iso_from_value(conv.get("created_at") or conv.get("occurred_at") or conv.get("create_time")),
            }
    return None


def _conversation_list(data: Any) -> list:
    if isinstance(data, list):
        return data
    if isinstance(data, dict):
        for key in ("conversations", "chats", "items", "data"):
            value = data.get(key)
            if isinstance(value, list):
                return value
            if isinstance(value, dict) and isinstance(value.get("conversations"), list):
                return value["conversations"]
    return []


def parse_export(data: Any, source: str = "chatgpt") -> list[dict]:
    """Parse raw export JSON (or path/string) into capture payloads."""
    parsed = load_maybe_json(data)
    conversations = _conversation_list(parsed)
    payloads: list[dict] = []
    source = (source or "chatgpt").lower()
    for conv in conversations:
        if not isinstance(conv, dict):
            continue
        if source == "claude":
            payload = parse_claude_conversation(conv)
        elif source == "chatgpt":
            payload = parse_chatgpt_conversation(conv)
            if payload is None and "chat_messages" in conv:
                payload = parse_claude_conversation(conv)
        else:
            payload = _generic_conversation(conv, source)
        if payload:
            payloads.append(payload)
    return payloads


def _payload_title(payload: Any) -> str:
    if not isinstance(payload, dict):
        return ""
    return str(payload.get("title") or "")[:60]


def import_conversations(store, payloads: list[dict], process: bool = True, limit: int | None = None) -> dict:
    payloads = list(payloads or [])
    summary = {
        "total": len(payloads),
        "imported": 0,
        "processed": 0,
        "inbox": 0,
        "filtered": 0,
        "duplicates": 0,
        "failed": 0,
        "rejected": 0,
        "items": 0,
        "events": [],
        "errors": [],
    }
    chosen = payloads[: int(limit)] if limit else payloads
    summary["considered"] = len(chosen)
    for payload in chosen:
        try:
            result = pipeline.ingest(store, payload, process=process)
        except Exception as exc:
            summary["failed"] += 1
            if len(summary["errors"]) < 10:
                summary["errors"].append(f"{_payload_title(payload)}: {type(exc).__name__}: {exc}")
            continue
        event = result.get("event") or {}
        status = result.get("status")
        if not result.get("accepted"):
            summary["rejected"] += 1
            if len(summary["errors"]) < 10:
                summary["errors"].append(f"{_payload_title(payload)}: {result.get('reason')}")
            continue
        summary["imported"] += 1
        if result.get("duplicate"):
            summary["duplicates"] += 1
            if len(summary["events"]) < 200:
                summary["events"].append(
                    {
                        "event_id": event.get("id"),
                        "title": event.get("title"),
                        "status": status,
                        "project_id": event.get("project_id"),
                        "duplicate": True,
                    }
                )
            continue
        summary["items"] += len(result.get("items") or [])
        if status == "processed":
            summary["processed"] += 1
        elif status == "needs_review":
            summary["inbox"] += 1
        elif status == "filtered":
            summary["filtered"] += 1
        elif status == "failed":
            summary["failed"] += 1
        if len(summary["events"]) < 200:
            summary["events"].append(
                {
                    "event_id": event.get("id"),
                    "title": event.get("title"),
                    "status": status,
                    "project_id": event.get("project_id"),
                }
            )
    return summary


def import_export(store, data: Any, source: str = "chatgpt", process: bool = True, limit: int | None = None) -> dict:
    payloads = parse_export(data, source=source)
    summary = import_conversations(store, payloads, process=process, limit=limit)
    summary["source"] = source
    return summary
