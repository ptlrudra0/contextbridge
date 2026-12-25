"""Memory curation: deduplication, corroboration, contradictions, supersession.

A raw capture event may produce several candidate items. Each candidate is
compared with the project's active memory before it is stored:

* duplicate / corroborating -> no new item, a source link is added
* contradiction with a newer authoritative statement -> old item superseded
* contradiction that cannot be resolved -> both kept, linked as ``contradicts``
* related or supporting -> new item created and linked

AI suggestions (status ``ai_suggestion``) are never allowed to supersede an
authoritative memory. All relations stay inside one project's own items.
"""

from __future__ import annotations

import re

from .memory_types import is_authoritative
from .privacy import normalize_domain
from .textutil import clamp, cosine, has_negation, jaccard, numbers, token_set
from .vectors import embed_one, unpack_vector

_ATTRIBUTION = re.compile(r"\n\nSource: [^\n]*\s*$", re.S)
_URL_LINE = re.compile(r"^\s*Source:\s*(\S+)", re.M)

RELATION_TYPES = ("supersedes", "contradicts", "supports", "related", "derived_from")

# Thresholds are tuned so both the lexical hash embedder (used in offline
# tests) and the semantic model2vec embedder behave sensibly.
DUP_SEMANTIC = 0.88
DUP_SEMANTIC_LEXICAL = 0.78
DUP_LEXICAL = 0.62
SUPPORT_SEMANTIC = 0.66
SUPPORT_LEXICAL = 0.46
RELATED_SEMANTIC = 0.46
RELATED_LEXICAL = 0.30
CONTRADICT_SEMANTIC = 0.40
CONTRADICT_LEXICAL = 0.45

_DECISION_KINDS = {"decision", "constraint", "requirement"}


def strip_attribution(body: str) -> str:
    """Remove the trailing 'Source: ...' provenance block before comparing text."""
    return _ATTRIBUTION.sub("", body or "").strip()


def source_url_from_body(body: str) -> str:
    match = _URL_LINE.search(body or "")
    return match.group(1).strip() if match and match.group(1).startswith("http") else ""


def _norm_title(title: str) -> str:
    return " ".join(re.sub(r"[^a-z0-9 ]+", " ", (title or "").lower()).split())


def _item_text(title: str, body: str) -> str:
    return f"{title or ''}\n{strip_attribution(body)}".strip()


def _compare(cand_vec: list[float] | None, cand_title: str, cand_body: str, row: dict) -> dict:
    row_vec = unpack_vector(row["vector"]) if row.get("vector") else None
    semantic = 0.0
    if cand_vec is not None and row_vec is not None and len(cand_vec) == len(row_vec):
        semantic = clamp(cosine(cand_vec, row_vec))
    row_title = row.get("title") or ""
    row_body = row.get("body") or ""
    cand_plain = strip_attribution(cand_body)
    row_plain = strip_attribution(row_body)
    lexical = jaccard(f"{cand_title} {cand_plain}", f"{row_title} {row_plain}")
    title_lex = jaccard(cand_title, row_title)
    cand_terms = token_set(f"{cand_title} {cand_plain}")
    row_terms = token_set(f"{row_title} {row_plain}")
    union = cand_terms | row_terms
    containment = len(cand_terms & row_terms) / max(1, min(len(cand_terms), len(row_terms)))
    return {
        "semantic": round(semantic, 4),
        "lexical": round(lexical, 4),
        "title_lexical": round(title_lex, 4),
        "containment": round(containment, 4),
        "negation_diff": has_negation(cand_plain) != has_negation(row_plain),
        "cand_numbers": numbers(cand_plain),
        "row_numbers": numbers(row_plain),
    }


def _is_duplicate(cand_title: str, row: dict, metrics: dict) -> bool:
    sem = metrics["semantic"]
    lex = metrics["lexical"]
    containment = metrics["containment"]
    if sem >= 0.92 and (lex >= 0.45 or containment >= 0.75):
        return True
    if sem >= 0.82 and lex >= 0.62:
        return True
    if lex >= 0.78:
        return True
    nt_cand = _norm_title(cand_title)
    nt_row = _norm_title(row.get("title") or "")
    if nt_cand and nt_cand == nt_row and (sem >= 0.55 or lex >= 0.5):
        return True
    if containment >= 0.9 and sem >= 0.75:
        return True
    return False


def _is_contradiction(cand_kind: str, cand_status: str, row: dict, metrics: dict) -> bool:
    row_kind = row.get("kind") or ""
    row_status = row.get("status") or ""
    sem = metrics["semantic"]
    lex = metrics["lexical"]
    topic_close = sem >= CONTRADICT_SEMANTIC or lex >= 0.42
    if not topic_close:
        return False
    # Never flag a suggestion against its own kind unless there is explicit
    # number/negation conflict; suggestions are grouped separately anyway.
    cand_numbers = metrics["cand_numbers"]
    row_numbers = metrics["row_numbers"]
    numbers_differ = bool(cand_numbers) != bool(row_numbers) or (
        bool(cand_numbers) and bool(row_numbers) and cand_numbers != row_numbers
    )
    if metrics["negation_diff"] and (sem >= 0.42 or lex >= 0.30):
        return True
    if numbers_differ and (sem >= 0.45 or lex >= 0.40) and (cand_numbers or row_numbers):
        if cand_kind == row_kind or {cand_kind, row_kind} <= _DECISION_KINDS | {"finding", "implementation"}:
            if lex >= 0.35 or sem >= 0.6:
                return True
    if cand_kind == row_kind and cand_kind in _DECISION_KINDS:
        # "Use SQLite" vs "Use Postgres" -> same frame, different object.
        if sem >= CONTRADICT_SEMANTIC and lex >= CONTRADICT_LEXICAL:
            return True
        if sem >= 0.72 and lex >= 0.30 and lex < 0.85:
            return True
    return False


def _active_items(store, project_id: str) -> list[dict]:
    con = store._con()
    try:
        rows = con.execute(
            """SELECT i.id, i.project_id, i.kind, i.status, i.title, i.body, i.tags,
                      i.confidence, i.superseded_by, i.source_url, i.source_app,
                      i.occurred_at, i.created_at, i.updated_at, e.vector
               FROM items i LEFT JOIN embeddings e ON e.item_id = i.id
               WHERE i.project_id = ? AND i.superseded_by = ''
               ORDER BY i.created_at DESC""",
            (project_id,),
        ).fetchall()
    finally:
        con.close()
    return [dict(r) for r in rows]


def _should_upgrade_existing(existing: dict, candidate: dict) -> bool:
    """Replace a stored suggestion/weaker item with a stronger candidate."""
    old_status = existing.get("status") or "user_note"
    new_status = candidate.get("status") or "user_note"
    if is_authoritative(new_status) and not is_authoritative(old_status):
        return True
    if old_status == "possible_idea" and new_status == "confirmed_decision":
        return True
    return False


def _supersede_allowed(existing: dict, candidate: dict, event: dict) -> bool:
    new_status = candidate.get("status") or "user_note"
    if new_status == "ai_suggestion" or not is_authoritative(new_status):
        return False
    old_status = existing.get("status") or "user_note"
    if old_status == "ai_suggestion":
        return True
    new_conf = float(candidate.get("confidence") or 0.0)
    old_conf = float(existing.get("confidence") if existing.get("confidence") is not None else 1.0)
    if new_conf + 0.12 < old_conf:
        return False
    new_time = event.get("occurred_at") or event.get("captured_at") or ""
    old_time = existing.get("occurred_at") or existing.get("created_at") or ""
    if new_time and old_time and new_time < old_time:
        return False
    return True


def _source_fields(event: dict, candidate: dict) -> dict:
    url = candidate.get("source_url") or event.get("url") or ""
    if not url:
        url = source_url_from_body(candidate.get("body") or "")
    meta = event.get("metadata") or {}
    app = ""
    if isinstance(meta, dict):
        app = str(meta.get("source_app") or meta.get("app") or "")
    app = app or event.get("source") or ""
    return {
        "url": url,
        "title": event.get("title") or candidate.get("title") or "",
        "source_app": app,
        "captured_at": event.get("captured_at") or event.get("occurred_at") or "",
    }


def curate_candidate(store, project: dict | str, event: dict, candidate: dict, vec: list[float] | None = None) -> dict:
    """Integrate one extracted candidate into a project's memory.

    Returns ``{"action": "created"|"duplicate"|"upgraded", "item": dict,
    "relations": [dict, ...]}``.
    """
    if isinstance(project, str):
        project = store.require_project(project)
    title = (candidate.get("title") or "").strip()
    body = (candidate.get("body") or "").strip()
    if not title:
        title = "Captured memory"
    if not body:
        body = title
    kind = candidate.get("kind") or "note"
    candidate = {**candidate, "title": title, "body": body, "kind": kind}
    text = _item_text(title, body)
    if vec is None:
        vec = embed_one(store.embedder, text)

    active = _active_items(store, project["id"])
    compared: list[tuple[dict, dict]] = []
    for row in active:
        row = {**row, "cand_kind": kind}
        metrics = _compare(vec, title, body, row)
        compared.append((row, metrics))

    # Duplicate with an existing active item?
    duplicates = [(row, m) for row, m in compared if _is_duplicate(title, row, m)]
    if duplicates:
        duplicates.sort(key=lambda pair: (pair[1]["semantic"], pair[1]["lexical"]), reverse=True)
        existing_row, metrics = duplicates[0]
        existing = store.get_item(existing_row["id"])
        if existing is None:
            existing = existing_row  # extremely unlikely race
        action = "duplicate"
        if _should_upgrade_existing(existing, candidate):
            # A confirmed decision replaces an unverified suggestion that said
            # roughly the same thing.
            source = _source_fields(event, candidate)
            updated = store.update_item(
                existing["id"],
                title=title,
                body=body,
                status=candidate.get("status"),
                confidence=max(float(existing.get("confidence") or 0), float(candidate.get("confidence") or 0)),
                source_url=source["url"] or existing.get("source_url") or "",
                source_app=source["source_app"] or existing.get("source_app") or "",
            )
            action = "upgraded"
            existing = updated or existing
        else:
            conf = max(float(existing.get("confidence") or 0), float(candidate.get("confidence") or 0))
            # Corroboration raises confidence slightly, capped at 0.99.
            con = store._con()
            try:
                source_count = con.execute(
                    "SELECT COUNT(*) FROM item_sources WHERE item_id = ?", (existing["id"],)
                ).fetchone()[0]
            finally:
                con.close()
            conf = min(0.99, max(conf, round(conf + (0.03 if source_count else 0.0), 3))) if source_count else conf
            existing = store.update_item(existing["id"], confidence=conf) or existing

        store.add_item_source(
            existing["id"],
            event_id=event.get("id"),
            **_source_fields(event, candidate),
        )
        # Record supporting link to the strongest other related item.
        relations = []
        for row, m in compared:
            if row["id"] == existing["id"]:
                continue
            if action == "upgraded" and m["semantic"] >= SUPPORT_SEMANTIC and not _is_contradiction(
                kind, candidate.get("status") or "user_note", row, m
            ):
                relations.append(
                    store.add_relation(existing["id"], row["id"], "supports", m["semantic"], "corroborated by capture")
                )
                break
        return {"action": action, "item": existing, "relations": relations}

    # No duplicate: decide contradictions / supersession and create the item.
    contradictory: list[tuple[dict, dict, bool]] = []
    for row, m in compared:
        if _is_contradiction(kind, candidate.get("status") or "user_note", row, m):
            supersede = _supersede_allowed(row, candidate, event)
            contradictory.append((row, m, supersede))
    contradictions = [c for c in contradictory if not c[2]]
    supersede_rows = [c for c in contradictory if c[2]]

    item = store.save_item(
        project["id"],
        title,
        body,
        kind=kind,
        tags=candidate.get("tags") or [],
        status=candidate.get("status"),
        source_event_id=event.get("id"),
        source_url=_source_fields(event, candidate)["url"],
        source_app=_source_fields(event, candidate)["source_app"],
        confidence=float(candidate.get("confidence") or 0.75),
        occurred_at=event.get("occurred_at") or "",
    )
    store.add_item_source(item["id"], event_id=event.get("id"), **_source_fields(event, candidate))

    relations: list[dict] = []
    # Supersession: new authoritative item wins; old item is archived, never deleted.
    for row, m, _ in supersede_rows[:4]:
        try:
            store.update_item(row["id"], superseded_by=item["id"])
            rel = store.add_relation(
                item["id"],
                row["id"],
                "supersedes",
                round(max(m["semantic"], m["lexical"]), 3),
                f"newer {candidate.get('status')} on {event.get('occurred_at') or event.get('captured_at') or 'capture'}",
            )
            relations.append(rel)
        except Exception:
            continue
    # Unresolved contradictions: both stay active, relationship recorded.
    for row, m, _ in contradictions[:4]:
        rel = store.add_relation(
            item["id"],
            row["id"],
            "contradicts",
            round(max(m["semantic"], m["lexical"]), 3),
            "possible conflict; review before relying on either",
        )
        relations.append(rel)

    # Supporting / related links (skip rows already superseded or contradicted).
    handled = {row["id"] for row, _, _ in contradictory}
    supports = 0
    related = 0
    for row, m in sorted(compared, key=lambda pair: max(pair[1]["semantic"], pair[1]["lexical"]), reverse=True):
        if row["id"] in handled:
            continue
        if supports < 3 and (
            (m["semantic"] >= SUPPORT_SEMANTIC and m["lexical"] >= 0.20)
            or m["lexical"] >= 0.50
            or (row.get("kind") == kind and m["semantic"] >= SUPPORT_SEMANTIC)
        ):
            try:
                rel = store.add_relation(
                    item["id"], row["id"], "supports", round(max(m["semantic"], m["lexical"]), 3), ""
                )
                relations.append(rel)
                supports += 1
                continue
            except Exception:
                pass
        if related < 3 and (m["semantic"] >= RELATED_SEMANTIC or m["lexical"] >= RELATED_LEXICAL):
            try:
                rel = store.add_relation(
                    item["id"], row["id"], "related", round(max(m["semantic"], m["lexical"]), 3), ""
                )
                relations.append(rel)
                related += 1
            except Exception:
                pass
        if supports >= 3 and related >= 3:
            break

    return {"action": "created", "item": item, "relations": relations}


def explain_similarity(store, candidate: dict, item_id: str) -> dict | None:
    """Debug helper: show why a candidate is similar to one stored item."""
    item = store.get_item(item_id)
    if not item:
        return None
    con = store._con()
    try:
        row = con.execute(
            "SELECT vector FROM embeddings WHERE item_id = ?", (item_id,)
        ).fetchone()
    finally:
        con.close()
    vec = embed_one(store.embedder, _item_text(candidate.get("title", ""), candidate.get("body", "")))
    row_dict = {
        **item,
        "cand_kind": candidate.get("kind") or item.get("kind"),
        "vector": row["vector"] if row else None,
    }
    metrics = _compare(vec, candidate.get("title", ""), candidate.get("body", ""), row_dict)
    metrics["duplicate"] = _is_duplicate(candidate.get("title", ""), row_dict, metrics)
    metrics["contradicts"] = _is_contradiction(
        candidate.get("kind") or "note", candidate.get("status") or "user_note", row_dict, metrics
    )
    return metrics
