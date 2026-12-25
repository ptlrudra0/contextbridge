"""Small text helpers shared by extraction, classification, ranking and relations."""

from __future__ import annotations

import math
import re
from collections import Counter
from datetime import datetime, timezone

_WORD = re.compile(r"[a-z0-9][a-z0-9_./:-]*")
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_SPACE = re.compile(r"[ \t]+")

STOPWORDS = frozenset(
    """
    a about above after again against all am an and any are aren't as at be because been before
    being below between both but by can can't cannot could couldn't did didn't do does doesn't
    doing don't down during each few for from further had hadn't has hasn't have haven't having
    he he'd he'll he's her here here's hers herself him himself his how how's i i'd i'll i'm i've
    if in into is isn't it it's its itself let's me more most mustn't my myself no nor not of off
    on once only or other ought our ours ourselves out over own same shan't she she'd she'll she's
    should shouldn't so some such than that that's the their theirs them themselves then there
    there's these they they'd they'll they're they've this those through to too under until up
    very was wasn't we we'd we'll we're we've were weren't what what's when when's where where's
    which while who who's whom why why's with won't would wouldn't you you'd you'll you're you've
    your yours yourself yourselves also just like get got using use used one two three new
    """.split()
)


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def clean_text(text: str, limit: int | None = None) -> str:
    """Normalise whitespace and control characters without touching meaning."""
    text = _CONTROL.sub("", str(text or ""))
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = "\n".join(_SPACE.sub(" ", line).strip() for line in text.split("\n"))
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    if limit is not None and len(text) > limit:
        text = text[:limit].rstrip()
    return text


def stem(word: str) -> str:
    """Very light plural stemming so 'connection' finds 'connections'."""
    if len(word) > 4 and word.endswith("ies"):
        return word[:-3] + "y"
    if len(word) > 3 and word.endswith("s") and not word.endswith(("ss", "us", "is")):
        return word[:-1]
    return word


def tokens(text: str, keep_stopwords: bool = False) -> list[str]:
    words = _WORD.findall(str(text or "").lower())
    out: list[str] = []
    for word in words:
        word = word.strip(".:/-")
        if not word:
            continue
        if not keep_stopwords and word in STOPWORDS:
            continue
        out.append(stem(word))
    return out


def token_set(text: str) -> set[str]:
    return set(tokens(text))


def jaccard_sets(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def jaccard(a: str, b: str) -> float:
    return jaccard_sets(token_set(a), token_set(b))


def numbers(text: str) -> set[str]:
    return set(re.findall(r"\b\d+(?:\.\d+)?\b", str(text or "")))


_NEGATIONS = re.compile(r"\b(?:not|no|never|without|avoid|avoiding|cannot|can't|don't|doesn't|won't|isn't|aren't|shouldn't)\b", re.I)


def has_negation(text: str) -> bool:
    return bool(_NEGATIONS.search(str(text or "")))


def cosine(a: list[float], b: list[float]) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a)) or 1.0
    nb = math.sqrt(sum(y * y for y in b)) or 1.0
    return dot / (na * nb)


def clamp(value: float, low: float = 0.0, high: float = 1.0) -> float:
    return max(low, min(high, value))


def top_terms(text: str, n: int = 12) -> list[str]:
    counts = Counter(tokens(text))
    return [word for word, _ in counts.most_common(n)]
