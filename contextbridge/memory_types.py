"""Kinds and evidence statuses for curated memory.

``kind`` says what an item is (a decision, a constraint, a finding...).
``status`` says how much it is trusted and by whom it was asserted, so an AI
assistant's suggestion is never stored as a confirmed decision.
"""

from __future__ import annotations

KINDS = (
    "decision",
    "constraint",
    "requirement",
    "finding",
    "question",
    "implementation",
    "idea",
    "note",
    "activity",
)

STATUSES = (
    "confirmed_decision",
    "possible_idea",
    "ai_suggestion",
    "sourced_finding",
    "verified_discovery",
    "completed_implementation",
    "unresolved_question",
    "constraint",
    "requirement",
    "user_note",
    "activity",
)

# Statuses that represent something the user (or a verified source) stands behind.
# Only these may supersede an older memory; ai_suggestion never can.
AUTHORITATIVE_STATUSES = frozenset(
    {
        "confirmed_decision",
        "verified_discovery",
        "sourced_finding",
        "completed_implementation",
        "constraint",
        "requirement",
        "user_note",
    }
)

KIND_DEFAULT_STATUS = {
    "decision": "confirmed_decision",
    "constraint": "constraint",
    "requirement": "requirement",
    "finding": "sourced_finding",
    "question": "unresolved_question",
    "implementation": "completed_implementation",
    "idea": "possible_idea",
    "note": "user_note",
    "activity": "activity",
}

# Display order in a context pack: current, actionable knowledge first.
STATUS_PRIORITY = {
    "confirmed_decision": 0,
    "constraint": 1,
    "requirement": 2,
    "verified_discovery": 3,
    "completed_implementation": 4,
    "sourced_finding": 5,
    "unresolved_question": 6,
    "possible_idea": 7,
    "ai_suggestion": 8,
    "user_note": 9,
    "activity": 10,
}

STATUS_LABELS = {
    "confirmed_decision": "confirmed decision",
    "possible_idea": "possible idea",
    "ai_suggestion": "AI suggestion (unverified)",
    "sourced_finding": "sourced finding",
    "verified_discovery": "verified discovery",
    "completed_implementation": "completed implementation",
    "unresolved_question": "unresolved question",
    "constraint": "constraint",
    "requirement": "requirement",
    "user_note": "user note",
    "activity": "activity",
}

KIND_ALIASES = {
    "decisions": "decision",
    "constraints": "constraint",
    "requirements": "requirement",
    "findings": "finding",
    "questions": "question",
    "implementations": "implementation",
    "ideas": "idea",
    "notes": "note",
    "activities": "activity",
}


def normalize_kind(kind: str | None, default: str = "note") -> str:
    value = (kind or "").strip().lower()
    value = KIND_ALIASES.get(value, value)
    return value if value in KINDS else default


def normalize_status(status: str | None, kind: str = "note") -> str:
    value = (status or "").strip().lower()
    if value in STATUSES:
        return value
    return KIND_DEFAULT_STATUS.get(normalize_kind(kind), "user_note")


def is_authoritative(status: str) -> bool:
    return status in AUTHORITATIVE_STATUSES


def status_rank(status: str) -> int:
    return STATUS_PRIORITY.get(status, 99)
