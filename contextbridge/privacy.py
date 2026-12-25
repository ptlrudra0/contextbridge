"""Privacy filters: excluded sites, sensitive pages, secret redaction.

These checks run on the backend even though the browser extension also applies
them client-side, so a buggy or old extension cannot bypass the user's choices.
"""

from __future__ import annotations

import re
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

from .textutil import clean_text

# Sign-in, payment, password-manager and banking hosts are never captured.
SENSITIVE_HOST_PATTERNS = [
    re.compile(p, re.I)
    for p in (
        r"(^|\.)accounts\.google\.com$",
        r"(^|\.)mail\.google\.com$",
        r"(^|\.)outlook\.(live|office|com)$",
        r"(^|\.)paypal\.com$",
        r"(^|\.)stripe\.com$",
        r"(^|\.)wise\.com$",
        r"(^|\.)1password\.com$",
        r"(^|\.)bitwarden\.com$",
        r"(^|\.)lastpass\.com$",
        r"(^|\.)dashlane\.com$",
        r"(^|\.)keepass\.(?:xc|info)$",
        r"(^|\.)icloud\.com$",
        r"(^|\.)bank[a-z0-9.-]*\.(?:com|net|org|in)$",
        r"(^|\.)chase\.com$",
        r"(^|\.)hdfcbank\.com$",
        r"(^|\.)icicibank\.com$",
        r"(^|\.)sbi\.co\.in$",
    )
]

SENSITIVE_PATH = re.compile(
    r"/(?:login|log-in|signin|sign-in|signup|sign-up|register|checkout|payment|payments|billing|"
    r"account/security|account/password|password|reset-password|verify|2fa|mfa|wallet|transfer)(?:/|$)",
    re.I,
)

# Token / secret shapes. Heuristic, not a guarantee; documented as such.
SECRET_PATTERNS = [
    re.compile(r"\bsk-[A-Za-z0-9_-]{16,}"),
    re.compile(r"\bsk-ant-[A-Za-z0-9_-]{16,}"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"\bASIA[0-9A-Z]{16}\b"),
    re.compile(r"\bghp_[A-Za-z0-9]{20,}"),
    re.compile(r"\bgho_[A-Za-z0-9]{20,}"),
    re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}"),
    re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}"),
    re.compile(r"\bAIza[0-9A-Za-z_-]{20,}"),
    re.compile(r"\b(?:sk|rk)_live_[A-Za-z0-9]{16,}"),
    re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{5,}"),
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z ]*PRIVATE KEY-----"),
    re.compile(r"(?i)\b(?:password|passwd|secret|api[_-]?key|access[_-]?token|auth[_-]?token)\s*[:=]\s*['\"]?[^\s'\"]{6,}"),
    re.compile(r"\bBearer\s+[A-Za-z0-9._~+/-]{20,}=*"),
]

_TRACKING_PARAMS = re.compile(r"^(utm_|fbclid$|gclid$|mc_cid$|mc_eid$|ref$|ref_src$|igshid$)", re.I)
_CARD_CANDIDATE = re.compile(r"(?<!\d)(?:\d[ -]?){13,19}(?!\d)")


def normalize_domain(value: str) -> str:
    """Accept a URL or hostname and return a bare lowercase hostname."""
    raw = (value or "").strip().lower()
    if not raw:
        return ""
    if "://" not in raw:
        raw = "http://" + raw
    parsed = urlparse(raw)
    host = (parsed.hostname or "").strip(".")
    if host.startswith("www."):
        host = host[4:]
    return host


def host_matches(host: str, domain: str) -> bool:
    host = (host or "").lower().strip(".")
    domain = normalize_domain(domain)
    if not host or not domain:
        return False
    return host == domain or host.endswith("." + domain)


def canonical_url(url: str) -> str:
    """Drop tracking parameters and fragments so repeats dedupe cleanly."""
    try:
        parsed = urlparse((url or "").strip())
        if parsed.scheme not in ("http", "https"):
            return (url or "").strip()
        query = sorted(
            (k, v) for k, v in parse_qsl(parsed.query, keep_blank_values=True) if not _TRACKING_PARAMS.match(k)
        )
        path = parsed.path.rstrip("/") or "/"
        return urlunparse((parsed.scheme, parsed.netloc.lower(), path, "", urlencode(query), ""))
    except Exception:
        return (url or "").strip()


def check_url(url: str, excluded_domains: list[str] | tuple[str, ...] = ()) -> tuple[bool, str]:
    """Is this URL safe to capture? Returns (allowed, reason)."""
    url = (url or "").strip()
    if not url:
        return True, "no_url"
    try:
        parsed = urlparse(url)
    except Exception:
        return False, "invalid_url"
    if parsed.scheme not in ("http", "https"):
        return False, "unsupported_scheme"
    host = (parsed.hostname or "").lower().strip(".")
    if not host:
        return False, "invalid_url"
    for pattern in SENSITIVE_HOST_PATTERNS:
        if pattern.search(host):
            return False, "sensitive_site"
    if SENSITIVE_PATH.search(parsed.path or ""):
        return False, "sensitive_page"
    for domain in excluded_domains or ():
        if host_matches(host, domain):
            return False, "excluded_domain"
    return True, "ok"


def domain_excluded(host: str, excluded_domains: list[str] | tuple[str, ...]) -> bool:
    return any(host_matches(host, d) for d in (excluded_domains or ()))


def _luhn(number: str) -> bool:
    digits = [int(ch) for ch in number if ch.isdigit()]
    if not 13 <= len(digits) <= 19:
        return False
    total = 0
    for index, digit in enumerate(reversed(digits)):
        if index % 2 == 1:
            digit *= 2
            if digit > 9:
                digit -= 9
        total += digit
    return total % 10 == 0


def contains_secret(text: str) -> bool:
    text = str(text or "")
    if any(pattern.search(text) for pattern in SECRET_PATTERNS):
        return True
    return bool(_CARD_CANDIDATE.search(text) and any(_luhn(m.group(0)) for m in _CARD_CANDIDATE.finditer(text)))


def redact_secrets(text: str) -> tuple[str, int]:
    """Replace credential-shaped spans with [REDACTED]. Returns (text, count)."""
    out = str(text or "")
    count = 0
    for pattern in SECRET_PATTERNS:
        out, n = pattern.subn("[REDACTED]", out)
        count += n
    if _CARD_CANDIDATE.search(out):
        def _card(match: re.Match) -> str:
            nonlocal count
            if _luhn(match.group(0)):
                count += 1
                return "[REDACTED]"
            return match.group(0)

        out = _CARD_CANDIDATE.sub(_card, out)
    return out, count


def redact_object(value):
    """Recursively redact strings inside JSON-like structures."""
    if isinstance(value, str):
        return redact_secrets(value)[0]
    if isinstance(value, list):
        return [redact_object(v) for v in value]
    if isinstance(value, dict):
        return {k: redact_object(v) for k, v in value.items()}
    return value


def sanitize_excerpt(text: str, limit: int = 240) -> str:
    return clean_text(text or "", limit=limit)
