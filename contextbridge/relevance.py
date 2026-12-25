"""Relevance scoring for events that were already matched to a project.

Classification answers "which project does this belong to?". Relevance answers
"is this worth turning into memory?" - a short page visit with no overlap with
project memory is kept in raw history but does not create noise items.
"""

from __future__ import annotations

from .classify import ProjectClassifier, event_text_for_embedding
from .textutil import clamp, tokens


def source_category(event: dict) -> str:
    """Map an event to the coarse source categories used in project policies."""
    source_kind = (event.get("source_kind") or "").strip().lower()
    source = (event.get("source") or "").strip().lower()
    meta = event.get("metadata") or {}
    if source_kind in ("note", "selection", "manual") or source in ("manual", "mcp", "cli", "note"):
        return "manual"
    if source_kind == "ai_conversation" or (isinstance(meta, dict) and meta.get("turns")):
        return "ai_chat"
    if source_kind == "youtube_video" or (
        isinstance(meta, dict) and (meta.get("transcript") or meta.get("segments"))
    ):
        return "youtube"
    return "web"


def lexical_overlap(text: str, project: dict) -> float:
    """Fraction of project vocabulary terms present in the event, 0..1."""
    event_terms = set(tokens(text))
    if not event_terms:
        return 0.0
    project_terms = set(
        tokens(
            f"{project.get('name', '')} {project.get('description', '')} {project.get('keywords', '')}"
        )
    )
    if not project_terms:
        return 0.0
    matched = project_terms & event_terms
    if not matched:
        return 0.0
    # Matching three meaningful project terms is already strong evidence.
    return clamp(len(matched) / min(6.0, float(len(project_terms))))


def assess_relevance(
    store,
    event: dict,
    project: dict | str,
    event_vec: list[float] | None = None,
    classifier: ProjectClassifier | None = None,
) -> float:
    """Return a 0..1 relevance score for an event inside a project."""
    if isinstance(project, str):
        project = store.require_project(project)
    source_kind = (event.get("source_kind") or "").lower()
    if source_kind in ("note", "selection", "manual") or event.get("requested_project_id"):
        return 1.0
    text = event_text_for_embedding(event)
    lexical = lexical_overlap(text, project)
    semantic = 0.0
    classifier = classifier or ProjectClassifier(store)
    if event_vec is None:
        try:
            event_vec = store.embedder.embed([text])[0]
        except Exception:
            event_vec = None
    if event_vec is not None:
        try:
            semantic = float(classifier.similarity_to_project(event_vec, project["id"]))
        except Exception:
            semantic = 0.0
    score = 0.55 * clamp(semantic) + 0.45 * lexical
    # Events from a domain already present in the project's own items are
    # somewhat more likely to be relevant even when word overlap is small.
    return round(clamp(score), 4)
