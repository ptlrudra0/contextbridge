"""Deterministic extraction of useful memory from a raw capture event.

No external model is required. Sentences are scored with explicit linguistic
patterns and information-density heuristics, and each candidate keeps the
distinction between what the user confirmed, what a source reported, and what an
AI assistant suggested.
"""

from __future__ import annotations

import re
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

from .memory_types import KIND_DEFAULT_STATUS, normalize_kind, normalize_status
from .privacy import sanitize_excerpt, SENSITIVE_HOST_PATTERNS
from .textutil import clean_text, jaccard, tokens

_CUE_PATTERNS: list[tuple[str, float, re.Pattern]] = [
    (
        "question",
        5.0,
        re.compile(
            r"\b(?:open\s+question|unclear|unsure|not\s+sure|tbd|to\s+be\s+determined|"
            r"need\s+to\s+(?:figure\s+out|investigate|check|decide)|still\s+need\s+to|"
            r"how\s+do\s+we|which\s+one\s+should)\b|\?\s*$",
            re.I,
        ),
    ),
    (
        "decision",
        4.8,
        re.compile(
            r"\b(?:we|i)\s+(?:have\s+)?(?:decided|decide|chose|choose|picked|selected|agreed|"
            r"settled\s+on|will\s+use|will\s+go\s+with|are\s+going\s+with|am\s+going\s+with)\b|"
            r"\b(?:decision|final\s+call)\s*[:\-]|"
            r"\b(?:let'?s|lets)\s+(?:use|go\s+with|adopt|switch\s+to|pick)\b|"
            r"\b(?:adopt|use|switch\s+to|going\s+with|choose|chose)\b[^.!?\n]{0,90}\binstead\s+of\b|"
            r"\b(?:we|i)\s+(?:will|'ll)\s+(?:use|go\s+with|adopt|build|store|keep)\b",
            re.I,
        ),
    ),
    (
        "implementation",
        4.5,
        re.compile(
            r"\b(?:implemented|shipped|deployed|merged|fixed|completed|built|wrote|added|"
            r"removed|refactored|resolved|finished|wired\s+up|landed)\b",
            re.I,
        ),
    ),
    (
        "constraint",
        4.2,
        re.compile(
            r"\b(?:must|required?|requirements?|cannot|can'?t|need(?:s)?\s+to|have\s+to|has\s+to|"
            r"limited\s+to|capped\s+at|only\s+supports?|constraints?|no\s+more\s+than|at\s+most|"
            r"at\s+least|deadline|max(?:imum)?\s+\d+|min(?:imum)?\s+\d+|allow(?:s)?\s+(?:only|up\s+to|\d+)|"
            r"don'?t\s+(?:exceed|use|allow)|budget\s+(?:is|of))\b",
            re.I,
        ),
    ),
    (
        "finding",
        4.0,
        re.compile(
            r"\b(?:found\s+that|discovered|learned\s+that|turns?\s+out|realized|noticed\s+that|"
            r"key\s+insight|key\s+trick|main\s+takeaway|the\s+key\s+is|breakthrough|solution\s+is|"
            r"solved(?:\s+by)?|works\s+by|the\s+trick\s+is|"
            r"root\s+cause|reveals?\s+that|shows?\s+that|important(?:\s+finding)?\s*:)\b",
            re.I,
        ),
    ),
    (
        "idea",
        3.6,
        re.compile(
            r"\b(?:idea(?:\s+is)?|maybe|perhaps|consider(?:ing)?|could\s+(?:try|use)|"
            r"alternative\s+is|proposal|suggest(?:ed|ion)?|recommend(?:ed|ation)?|"
            r"might\s+be\s+worth|one\s+option|what\s+if)\b",
            re.I,
        ),
    ),
]

_BOILERPLATE = re.compile(
    r"(?:accept\s+(?:all\s+)?cookies|we\s+use\s+cookies|cookie\s+policy|subscribe\s+to|"
    r"newsletter|sign\s+in|log\s+in|create\s+an?\s+account|all\s+rights\s+reserved|"
    r"privacy\s+policy|terms\s+(?:of\s+service|and\s+conditions)|enable\s+javascript|"
    r"javascript\s+is\s+disabled|skip\s+to\s+(?:content|main)|share\s+on\s+(?:facebook|twitter|x)|"
    r"advertisement|sponsored|related\s+articles|read\s+more\s*$)",
    re.I,
)

_AI_PREAMBLE = re.compile(
    r"^(?:sure|of\s+course|certainly|great\s+question|here(?:'s|\s+is)\s+(?:a|an|the|how)|"
    r"i\s+(?:can|will)\s+help|let\s+me\s+know|hope\s+this\s+helps|as\s+an\s+ai)\b",
    re.I,
)

_INFO_BOOSTERS = re.compile(
    r"\b(?:how|why|because|works?|using|use|api|code|install|configure|configuration|example|"
    r"result|reason|support|limit|error|fix|solution|steps?|guide|tutorial|definition|"
    r"architecture|database|server|client|library|framework|protocol|algorithm|performance|"
    r"security|deploy|build|test|version|default|option|feature)\b",
    re.I,
)

_ATTRIBUTION_FOOTER = re.compile(r"\n\nSource: .*$", re.S)


def split_sentences(text: str) -> list[str]:
    """Split prose/bullets into clean sentence-like units."""
    text = clean_text(text)
    units: list[str] = []
    for raw_line in text.split("\n"):
        line = raw_line.strip()
        if not line:
            continue
        line = re.sub(r"^\s*(?:[-*•▪◦●]|\d+[.)])\s+", "", line).strip()
        if not line or len(line) < 6:
            continue
        if len(line) > 600:
            # Split very long unbroken lines on sentence punctuation or commas.
            parts = re.split(r"(?<=[.!?])\s+|(?<=[;])\s+", line)
        else:
            parts = re.split(r"(?<=[.!?])\s+(?=[A-Z0-9\"'(\[])", line)
        for part in parts:
            part = part.strip()
            if not part or len(part) < 8:
                continue
            if len(part) > 500:
                part = part[:497].rstrip() + "..."
            units.append(part)
    return units


def is_boilerplate(sentence: str) -> bool:
    if not sentence or len(sentence) < 12:
        return True
    if _BOILERPLATE.search(sentence):
        return True
    letters = sum(ch.isalpha() for ch in sentence)
    return letters < max(6, len(sentence) * 0.45)


def detect_kind(sentence: str) -> tuple[str, float] | None:
    """Return (kind, priority) for the strongest cue in a sentence, or None."""
    best: tuple[str, float] | None = None
    for kind, priority, pattern in _CUE_PATTERNS:
        if not pattern.search(sentence):
            continue
        # "question" without a question mark or explicit cue should not win just
        # because the sentence ends with '?' inside quotes etc.
        if kind == "question" and not (sentence.rstrip().endswith("?") or re.search(r"\b(?:open question|tbd|unclear|unsure|investigate|decide)\b", sentence, re.I)):
            continue
        if best is None or priority > best[1]:
            best = (kind, priority)
    return best


def make_title(text: str, limit: int = 88) -> str:
    text = clean_text(text)
    text = re.sub(r"^[#>*\-\d.\s]+", "", text)
    text = re.sub(r"[*_`]+", "", text)
    text = " ".join(text.split())
    if not text:
        return ""
    if len(text) > limit:
        cut = text[:limit].rsplit(" ", 1)[0].rstrip(" ,;:-")
        text = (cut or text[:limit]).rstrip() + "…"
    return text


def informative_score(sentence: str, position: int = 0) -> float:
    length = len(sentence)
    if length < 25 or length > 420:
        return 0.0
    score = 0.0
    if 45 <= length <= 260:
        score += 1.4
    elif length >= 30:
        score += 0.6
    if re.search(r"\d", sentence):
        score += 0.8
    if re.search(r"\b[A-Z]{2,}\b", sentence):
        score += 0.4
    if re.search(r"[`()/]|[_\-]{2,}|\b[a-z]+_[a-z_]+\b|\b[a-z]+[A-Z][a-z]+\b", sentence):
        score += 0.6
    score += min(1.2, 0.35 * len(_INFO_BOOSTERS.findall(sentence)))
    if re.search(r"[:;]", sentence):
        score += 0.2
    score += max(0.0, 0.7 - position * 0.01)
    return score


def top_informative(text_or_sentences: str | list[str], k: int = 4) -> list[str]:
    sentences = (
        [s for s in split_sentences(text_or_sentences)]
        if isinstance(text_or_sentences, str)
        else list(text_or_sentences)
    )
    scored: list[tuple[float, int, str]] = []
    for index, sentence in enumerate(sentences):
        if is_boilerplate(sentence) or _AI_PREAMBLE.match(sentence):
            continue
        score = informative_score(sentence, index)
        if score > 0.8:
            scored.append((score, index, sentence))
    scored.sort(key=lambda row: row[0], reverse=True)
    picked: list[tuple[int, str]] = []
    for _, index, sentence in scored:
        if any(jaccard(sentence, other) > 0.6 for _, other in picked):
            continue
        picked.append((index, sentence))
        if len(picked) >= k:
            break
    picked.sort(key=lambda pair: pair[0])
    return [sentence for _, sentence in picked]


def _source_line(event: dict) -> str:
    url = (event.get("url") or "").strip()
    meta = event.get("metadata") if isinstance(event.get("metadata"), dict) else {}
    app = (
        event.get("source_app")
        or meta.get("source_app")
        or meta.get("app")
        or event.get("source")
        or "capture"
    ).strip()
    title = make_title(event.get("title") or "", 120)
    label = app
    if title:
        label = f"{app}: {title}"
    if url:
        return f"Source: {url} ({label})"
    return f"Source: {label}"


def _with_attribution(body: str, event: dict) -> str:
    body = _ATTRIBUTION_FOOTER.sub("", body or "").strip()
    return f"{body}\n\n{_source_line(event)}"


def _neighbor(sentences: list[str], index: int) -> str:
    for offset in (1, -1):
        j = index + offset
        if 0 <= j < len(sentences):
            candidate = sentences[j]
            if 25 <= len(candidate) <= 300 and not is_boilerplate(candidate):
                if not detect_kind(candidate):
                    return candidate
    return ""


def _confidence_for(kind: str, priority: float, role: str) -> float:
    base = {"decision": 0.88, "constraint": 0.82, "requirement": 0.82, "implementation": 0.78,
            "finding": 0.76, "question": 0.7, "idea": 0.6}.get(kind, 0.65)
    if role == "assistant":
        return min(base, 0.55)
    return min(0.95, base + max(0.0, (priority - 4.0) * 0.02))


def _normalize_role(role: str | None) -> str:
    value = (role or "").strip().lower()
    if value in ("user", "human", "me", "prompt"):
        return "user"
    if value in ("assistant", "ai", "model", "bot", "chatgpt", "claude", "gemini"):
        return "assistant"
    if value in ("system", "tool", "developer"):
        return "system"
    return "assistant"


def _conversation_candidates(event: dict, meta: dict) -> list[dict]:
    raw_turns = meta.get("turns") or []
    turns: list[tuple[str, str]] = []
    if isinstance(raw_turns, list):
        for turn in raw_turns:
            if not isinstance(turn, dict):
                continue
            role = _normalize_role(turn.get("role") or turn.get("author") or turn.get("from"))
            text = turn.get("text") or turn.get("content") or turn.get("message") or ""
            if isinstance(text, list):
                text = " ".join(str(t.get("text", t)) if isinstance(t, dict) else str(t) for t in text)
            text = clean_text(str(text), limit=8000)
            if text and role != "system":
                turns.append((role, text))
    if not turns and event.get("content"):
        turns = [("assistant", clean_text(event["content"], limit=12000))]

    candidates: list[dict] = []
    seen: set[str] = set()

    for turn_index, (role, text) in enumerate(turns):
        sentences = split_sentences(text)
        for index, sentence in enumerate(sentences):
            if is_boilerplate(sentence) or _AI_PREAMBLE.match(sentence):
                continue
            if role == "assistant" and len(sentence) < 35:
                continue
            detected = detect_kind(sentence)
            if not detected and role == "assistant" and _INFO_BOOSTERS.search(sentence) and len(sentence) >= 60:
                # Assistant explanations without an explicit cue still make a
                # useful suggestion if they carry technical information.
                detected = ("finding", 3.0)
            if not detected:
                continue
            kind, priority = detected
            if role == "assistant" and kind == "question":
                continue  # assistant clarifying questions are not project questions
            key = " ".join(tokens(sentence)[:12])
            if not key or key in seen:
                continue
            seen.add(key)

            if role == "user":
                status = "user_note" if kind == "finding" else KIND_DEFAULT_STATUS.get(kind, "user_note")
                if kind == "idea":
                    status = "possible_idea"
            else:
                status = "ai_suggestion"

            context = _neighbor(sentences, index)
            body = sentence
            if context:
                body += " " + context
            body = _with_attribution(body, event)
            candidates.append(
                {
                    "kind": kind,
                    "status": status,
                    "title": make_title(sentence),
                    "body": body,
                    "tags": ["conversation", f"role-{role}", kind],
                    "confidence": _confidence_for(kind, priority, role),
                    "priority": priority,
                    "role": role,
                    "turn_index": turn_index,
                    "excerpt": sanitize_excerpt(sentence, 300),
                }
            )

    # Keep the strongest candidates, preserving conversation order.
    if len(candidates) > 7:
        ranked = sorted(candidates, key=lambda c: (c["priority"], c["confidence"]), reverse=True)[:7]
        order = {id(c): i for i, c in enumerate(candidates)}
        candidates = sorted(ranked, key=lambda c: order[id(c)])

    if not candidates:
        text = "\n".join(t for r, t in turns if r == "assistant") or "\n".join(t for _, t in turns)
        points = top_informative(text, 3)
        if points:
            title = event.get("title") or "AI conversation"
            body = "\n".join(f"- {p}" for p in points)
            candidates.append(
                {
                    "kind": "finding",
                    "status": "ai_suggestion",
                    "title": f"Key points from conversation: {make_title(title, 60)}",
                    "body": _with_attribution(body, event),
                    "tags": ["conversation", "summary"],
                    "confidence": 0.5,
                    "priority": 2.5,
                    "role": "assistant",
                    "turn_index": 0,
                    "excerpt": sanitize_excerpt(points[0], 300),
                }
            )
    return candidates


def _parse_timestamp(value) -> int:
    try:
        if isinstance(value, (int, float)):
            return max(0, int(value))
        text = str(value or "").strip()
        if not text:
            return 0
        if ":" in text:
            parts = [float(p) for p in text.split(":")]
            seconds = 0.0
            for part in parts:
                seconds = seconds * 60 + part
            return int(seconds)
        return int(float(text))
    except Exception:
        return 0


def format_timestamp(seconds: int) -> str:
    seconds = max(0, int(seconds))
    return f"{seconds // 60:02d}:{seconds % 60:02d}"


def youtube_timestamp_url(url: str, seconds: int) -> str:
    if not url or seconds <= 0:
        return url
    try:
        parsed = urlparse(url)
        if "youtube.com" not in (parsed.hostname or "") and "youtu.be" not in (parsed.hostname or ""):
            return url
        query = dict(parse_qsl(parsed.query, keep_blank_values=True))
        query["t"] = f"{int(seconds)}s"
        return urlunparse(parsed._replace(query=urlencode(query)))
    except Exception:
        return url


def _youtube_candidates(event: dict, meta: dict) -> list[dict]:
    raw_segments = meta.get("segments") or []
    segments: list[tuple[int, str]] = []
    if isinstance(raw_segments, list):
        for seg in raw_segments:
            if not isinstance(seg, dict):
                continue
            text = clean_text(str(seg.get("text") or seg.get("content") or ""))
            if not text:
                continue
            start = _parse_timestamp(seg.get("t", seg.get("start", seg.get("offset", 0))))
            segments.append((start, text))
    if not segments and meta.get("transcript"):
        transcript = clean_text(str(meta["transcript"]))
        if transcript:
            for i, line in enumerate(transcript.split("\n")):
                line = line.strip()
                if not line:
                    continue
                m = re.match(r"^\[?(\d{1,2}:\d{2}(?::\d{2})?)\]?\s*(.+)$", line)
                if m:
                    segments.append((_parse_timestamp(m.group(1)), clean_text(m.group(2))))
                else:
                    segments.append((0, clean_text(line)))
    if not segments and event.get("content"):
        segments = [(0, clean_text(event["content"], limit=12000))]

    # Build timestamped sentence stream: (seconds, sentence)
    stream: list[tuple[int, str]] = []
    for start, text in segments:
        for sentence in split_sentences(text):
            stream.append((start, sentence))

    candidates: list[dict] = []
    seen: set[str] = set()
    signals = 0
    for index, (seconds, sentence) in enumerate(stream):
        if is_boilerplate(sentence):
            continue
        detected = detect_kind(sentence)
        if not detected:
            continue
        kind, priority = detected
        if kind == "question" and not re.search(r"\b(?:open question|tbd|unclear|need to investigate)\b", sentence, re.I):
            continue  # rhetorical questions in videos are noise
        key = " ".join(tokens(sentence)[:12])
        if not key or key in seen:
            continue
        seen.add(key)
        signals += 1
        if signals > 3:
            break
        stamp = format_timestamp(seconds)
        context = ""
        for offset in (1, -1):
            j = index + offset
            if 0 <= j < len(stream) and not detect_kind(stream[j][1]):
                cand = stream[j][1]
                if 25 <= len(cand) <= 300 and not is_boilerplate(cand):
                    context = cand
                    break
        body = f"[{stamp}] {sentence}"
        if context:
            body += f" {context}"
        candidate = {
            "kind": kind,
            "status": "sourced_finding",
            "title": f"{make_title(sentence, 80)} [{stamp}]",
            "body": _with_attribution(body, event),
            "tags": ["youtube", "transcript", kind],
            "confidence": round(min(0.8, _confidence_for(kind, priority, "source")), 2),
            "priority": priority,
            "excerpt": sanitize_excerpt(sentence, 300),
            "timestamp": seconds,
        }
        stamp_url = youtube_timestamp_url(event.get("url") or "", seconds)
        if stamp_url and stamp_url != event.get("url"):
            candidate["source_url"] = stamp_url
        candidates.append(candidate)

    content = event.get("content") or " ".join(text for _, text in segments)
    if len(clean_text(content)) >= 300 or (meta.get("transcript") and not candidates):
        scored: list[tuple[float, int, int, str]] = []
        for index, (seconds, sentence) in enumerate(stream):
            if is_boilerplate(sentence):
                continue
            score = informative_score(sentence, index)
            if score > 0.9:
                scored.append((score, index, seconds, sentence))
        scored.sort(key=lambda row: row[0], reverse=True)
        points: list[tuple[int, int, str]] = []
        for _, index, seconds, sentence in scored:
            if any(jaccard(sentence, other[2]) > 0.6 for other in points):
                continue
            points.append((index, seconds, sentence))
            if len(points) >= 4:
                break
        points.sort(key=lambda row: row[0])
        if points:
            prefix = "Key points from video" if event.get("title") else "Key points"
            title = f"{prefix}: {make_title(event.get('title') or 'video', 70)}"
            lines = []
            for _, seconds, sentence in points:
                lines.append(f"- [{format_timestamp(seconds)}] {sentence}")
            candidates.append(
                {
                    "kind": "finding",
                    "status": "sourced_finding",
                    "title": title,
                    "body": _with_attribution("\n".join(lines), event),
                    "tags": ["youtube", "summary"],
                    "confidence": 0.6,
                    "priority": 2.5,
                    "excerpt": sanitize_excerpt(points[0][2], 300),
                }
            )
    return candidates[:5]


def _text_candidates(event: dict) -> list[dict]:
    content = clean_text(event.get("content") or "", limit=20000)
    if not content:
        return []
    sentences = split_sentences(content)
    if not sentences:
        return []
    candidates: list[dict] = []
    seen: set[str] = set()
    signals: list[tuple[float, int, str, str]] = []
    for index, sentence in enumerate(sentences):
        if is_boilerplate(sentence):
            continue
        detected = detect_kind(sentence)
        if not detected:
            continue
        kind, priority = detected
        if kind == "question" and not re.search(
            r"\b(?:open question|tbd|to be determined|unclear|need to investigate)\b", sentence, re.I
        ):
            continue
        key = " ".join(tokens(sentence)[:12])
        if not key or key in seen:
            continue
        seen.add(key)
        signals.append((priority + informative_score(sentence, index) * 0.25, index, kind, sentence))
    signals.sort(key=lambda row: row[0], reverse=True)
    selected: list[tuple[int, str, str]] = []
    for score, index, kind, sentence in signals[:3]:
        if any(jaccard(sentence, s[2]) > 0.65 for s in selected):
            continue
        selected.append((index, kind, sentence))
    selected.sort(key=lambda row: row[0])

    for index, kind, sentence in selected:
        context = _neighbor(sentences, index)
        body = sentence + (f" {context}" if context else "")
        candidates.append(
            {
                "kind": kind,
                "status": "sourced_finding",
                "title": make_title(sentence),
                "body": _with_attribution(body, event),
                "tags": ["web", kind],
                "confidence": _confidence_for(kind, 4.0, "source"),
                "priority": 4.0,
                "excerpt": sanitize_excerpt(sentence, 300),
            }
        )

    if len(content) >= 300 and (not candidates or len(content) >= 1200):
        points = top_informative(sentences, 4)
        if points:
            title = event.get("title") or make_title(points[0], 70) or "Captured page"
            body = "\n".join(f"- {p}" for p in points)
            candidates.append(
                {
                    "kind": "finding",
                    "status": "sourced_finding",
                    "title": f"{make_title(title, 80)}",
                    "body": _with_attribution(body, event),
                    "tags": ["web", "summary"],
                    "confidence": 0.55,
                    "priority": 2.5,
                    "excerpt": sanitize_excerpt(points[0], 300),
                }
            )
    return candidates[:4]


def _manual_candidates(event: dict, meta: dict) -> list[dict]:
    content = clean_text(event.get("content") or "", limit=12000)
    if not content:
        return []
    provided_kind = meta.get("item_kind") or meta.get("kind")
    provided_status = meta.get("item_status") or meta.get("status")
    if provided_kind:
        kind = normalize_kind(provided_kind, "note")
    else:
        detected = detect_kind(split_sentences(content)[0]) if split_sentences(content) else None
        kind = detected[0] if detected else "note"
    status = normalize_status(provided_status, kind) if provided_status else KIND_DEFAULT_STATUS.get(kind, "user_note")
    title = make_title(event.get("title") or "", 110) or make_title(content.splitlines()[0], 90) or "Captured note"
    tag_list = ["manual"]
    for tag in list(meta.get("tags") or []) + [kind]:
        value = str(tag).strip()
        if value and value not in tag_list:
            tag_list.append(value)
    body = _with_attribution(content, event)
    return [
        {
            "kind": kind,
            "status": status,
            "title": title,
            "body": body,
            "tags": tag_list,
            "confidence": 0.9,
            "priority": 5.0,
            "excerpt": sanitize_excerpt(content, 300),
        }
    ]


def extract_candidates(event: dict) -> list[dict]:
    """Return curated memory candidates for one stored capture event."""
    meta = event.get("metadata") or {}
    if not isinstance(meta, dict):
        meta = {}
    source_kind = (event.get("source_kind") or "").strip().lower()
    source = (event.get("source") or "").strip().lower()

    if source_kind in ("note", "selection", "manual") or source in ("manual", "mcp", "cli", "note"):
        return _manual_candidates(event, meta)
    if source_kind == "ai_conversation" or meta.get("turns"):
        return _conversation_candidates(event, meta)
    if source_kind == "youtube_video" or meta.get("segments") or meta.get("transcript"):
        return _youtube_candidates(event, meta)
    if source_kind in ("page_visit", "visit"):
        return []
    if source_kind in ("activity", "app_activity"):
        return []
    return _text_candidates(event)


def make_fallback_candidate(event: dict) -> dict:
    """Used when a user explicitly files an inbox event that had no extractable cue."""
    content = clean_text(event.get("content") or "", limit=4000)
    title = make_title(event.get("title") or "", 100) or make_title(content.splitlines()[0], 90) if content else ""
    title = title or f"Captured from {event.get('source_app') or event.get('source') or 'activity'}"
    kind = normalize_kind((event.get("metadata") or {}).get("item_kind"), "note")
    if not content:
        url = event.get("url") or ""
        content = f"Page title: {event.get('title') or '(none)'}\nURL: {url}" if url else title
    status = KIND_DEFAULT_STATUS.get(kind, "user_note")
    if event.get("source_kind") == "web_page" and kind == "note":
        status = "sourced_finding"
    return {
        "kind": kind,
        "status": status,
        "title": title,
        "body": _with_attribution(content, event),
        "tags": ["filed"],
        "confidence": 0.7,
        "priority": 1.0,
        "excerpt": sanitize_excerpt(content, 300),
    }


def is_sensitive_page_url(url: str) -> bool:
    from .privacy import check_url

    return not check_url(url)[0] and any(p.search((urlparse(url).hostname or "")) for p in SENSITIVE_HOST_PATTERNS)
