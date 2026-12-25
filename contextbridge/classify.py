"""Automatic project identification from content, vocabulary, context and corrections.

The classifier is deliberately conservative: if the best project is not clearly
ahead of the runner-up, the event goes to the unclassified inbox instead of being
filed into the wrong project.
"""

from __future__ import annotations

import re
from collections import Counter
from urllib.parse import urlparse

from .privacy import normalize_domain
from .textutil import clamp, cosine, tokens
from .vectors import unpack_vector

GENERIC_HOSTS = frozenset(
    {
        "google.com", "www.google.com", "bing.com", "www.bing.com", "duckduckgo.com",
        "youtube.com", "www.youtube.com", "youtu.be", "github.com", "www.github.com",
        "reddit.com", "www.reddit.com", "medium.com", "stackoverflow.com", "www.stackoverflow.com",
        "wikipedia.org", "en.wikipedia.org", "x.com", "twitter.com", "news.ycombinator.com",
    }
)


def event_text_for_embedding(event: dict, limit: int = 4000) -> str:
    """The text an event is embedded from: title, conversation/transcript, URL words."""
    parts = [event.get("title") or ""]
    meta = event.get("metadata") or {}
    content = event.get("content") or ""
    if content:
        parts.append(str(content)[:limit])
    else:
        if isinstance(meta.get("turns"), list):
            for turn in meta["turns"][:20]:
                if isinstance(turn, dict):
                    parts.append(str(turn.get("text") or turn.get("content") or "")[:1500])
        if isinstance(meta.get("segments"), list):
            for seg in meta["segments"][:80]:
                if isinstance(seg, dict):
                    parts.append(str(seg.get("text") or seg.get("content") or "")[:400])
        if meta.get("transcript"):
            parts.append(str(meta["transcript"])[:limit])
    url = event.get("url") or ""
    if url:
        parsed = urlparse(url)
        words = re.sub(r"[^a-zA-Z0-9]+", " ", f"{parsed.netloc} {parsed.path} {parsed.query}")
        parts.append(words[:300])
    return "\n".join(p for p in parts if p).strip()[: limit + 2000]


def _project_rows(store) -> list[dict]:
    con = store._con()
    try:
        projects = [dict(r) for r in con.execute("SELECT * FROM projects ORDER BY created_at ASC").fetchall()]
        item_rows = con.execute(
            """SELECT i.id, i.project_id, i.title, i.body, i.tags, i.source_url, i.status,
                      e.vector, e.dim
               FROM items i LEFT JOIN embeddings e ON e.item_id = i.id
               WHERE i.superseded_by = ''"""
        ).fetchall()
    finally:
        con.close()
    by_project: dict[str, list] = {p["id"]: [] for p in projects}
    for row in item_rows:
        by_project.setdefault(row["project_id"], []).append(row)
    out = []
    for p in projects:
        keywords = [k.strip() for k in (p.get("keywords") or "").split(",") if k.strip()]
        allowed_sources = [s.strip().lower() for s in (p.get("allowed_sources") or "").split(",") if s.strip()]
        items = by_project.get(p["id"], [])
        vocab: Counter = Counter()

        def add_text(text: str, weight: float) -> None:
            for term in tokens(text):
                vocab[term] += weight

        add_text(p["name"], 4.0)
        for keyword in keywords:
            add_text(keyword, 4.0)
        add_text(p.get("description") or "", 1.5)
        domains: set[str] = set()
        vecs: list[list[float]] = []
        for item in items:
            add_text(item["title"], 2.0)
            add_text(item["tags"].replace(",", " "), 2.0)
            # Only the leading part of a long body contributes vocabulary.
            add_text((item["body"] or "")[:600], 0.5)
            if item["vector"]:
                vec = unpack_vector(item["vector"])
                if len(vec) == item["dim"]:
                    vecs.append(vec)
            host = normalize_domain(item["source_url"] or "")
            if host and host not in GENERIC_HOSTS:
                domains.add(host)
        profile_text = " ".join(
            part for part in [
                p["name"],
                p.get("description") or "",
                " ".join(keywords),
                " ".join(item["title"] for item in items[:10]),
            ] if part
        )[:2000]
        out.append(
            {
                "id": p["id"],
                "name": p["name"],
                "description": p.get("description") or "",
                "keywords": keywords,
                "auto_capture": bool(int(p.get("auto_capture") if p.get("auto_capture") is not None else 1)),
                "allowed_sources": allowed_sources,
                "profile_text": profile_text,
                "vocab": vocab,
                "vectors": vecs,
                "domains": domains,
            }
        )
    return out


def _feedback_rows(store) -> list[dict]:
    con = store._con()
    try:
        return [dict(r) for r in con.execute(
            "SELECT * FROM classification_feedback ORDER BY created_at ASC"
        ).fetchall()]
    finally:
        con.close()


def _sim_to_unit(sim: float) -> float:
    return clamp((sim - 0.10) / 0.45)


class ProjectClassifier:
    def __init__(self, store) -> None:
        self.store = store

    def _embed_many(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        return self.store.embedder.embed(texts)

    def classify(self, event: dict, event_vec: list[float] | None = None, category: str = "manual") -> dict:
        data = _project_rows(self.store)
        feedback = _feedback_rows(self.store)
        if not data:
            return {
                "project_id": None, "project_name": None, "confidence": 0.0,
                "inbox": True, "reason": "no projects exist yet", "scores": {}, "margin": 0.0,
            }
        text = event_text_for_embedding(event)
        if event_vec is None:
            event_vec = self._embed_many([text])[0]

        profile_vecs = self._embed_many([p["profile_text"] for p in data])
        feedback_vecs = self._embed_many([fb["text"] for fb in feedback])
        feedback_by_project: dict[str, list[tuple[list[float], str]]] = {}
        for fb, vec in zip(feedback, feedback_vecs):
            feedback_by_project.setdefault(fb["project_id"], []).append((vec, fb["text"]))

        event_terms = Counter(tokens(text))
        if not event_terms:
            event_terms = Counter(tokens(event.get("title") or ""))
        host = normalize_domain(event.get("url") or "")
        settings = self.store.get_settings()
        threshold = float(settings.get("auto_assign_threshold", 0.34))
        margin_threshold = float(settings.get("auto_assign_margin", 0.06))

        tabs = (event.get("context") or {}).get("open_tabs") or []
        tab_terms = Counter()
        if isinstance(tabs, list):
            for tab in tabs[:20]:
                if isinstance(tab, dict):
                    tab_terms.update(tokens(f"{tab.get('title', '')} {tab.get('url', '')}"))

        scored: list[dict] = []
        for project, pvec in zip(data, profile_vecs):
            eligible = project["auto_capture"]
            if project["allowed_sources"] and category not in project["allowed_sources"]:
                eligible = False

            item_sims = sorted(
                (cosine(event_vec, vec) for vec in project["vectors"] if len(vec) == len(event_vec)),
                reverse=True,
            )
            emb_top = _sim_to_unit(item_sims[0]) if item_sims else 0.0
            emb_avg = _sim_to_unit(sum(item_sims[:3]) / len(item_sims[:3])) if item_sims else 0.0
            emb_profile = _sim_to_unit(cosine(event_vec, pvec))

            vocab = project["vocab"]
            if vocab and event_terms:
                ranked = vocab.most_common(30)
                total_w = sum(w for _, w in ranked) or 1.0
                matched_rows = [(term, w) for term, w in ranked if term in event_terms]
                matched_w = sum(w for _, w in matched_rows)
                recall = matched_w / total_w
                total_e = sum(event_terms.values()) or 1
                matched_e = sum(n for term, n in event_terms.items() if term in vocab)
                precision = matched_e / total_e
                lex = clamp(0.75 * recall * 1.7 + 0.25 * precision * 1.6)
                matched_terms = [term for term, _ in matched_rows[:4]]
            else:
                lex = 0.0
                matched_terms = []

            # Explicit project keywords are a strong, deliberate signal.
            kw_signal = 0.0
            matched_keywords: list[str] = []
            if project["keywords"] and event_terms:
                for keyword in project["keywords"]:
                    kw_terms = set(tokens(keyword))
                    if kw_terms and kw_terms <= set(event_terms):
                        matched_keywords.append(keyword)
                coverage = clamp(len(matched_keywords) / min(2, len(project["keywords"])))
                kw_signal = 0.26 * coverage
                for keyword in matched_keywords[:4]:
                    for term in tokens(keyword):
                        if term not in matched_terms:
                            matched_terms.append(term)
                matched_terms = matched_terms[:6]

            fb_sim = 0.0
            fb_domain = False
            for fvec, ftext in feedback_by_project.get(project["id"], []):
                if len(fvec) == len(event_vec):
                    fb_sim = max(fb_sim, _sim_to_unit(cosine(event_vec, fvec)))
                if host and host not in GENERIC_HOSTS and host in ftext.lower():
                    fb_domain = True

            domain_boost = 0.08 if host and host in project["domains"] else 0.0
            context_boost = 0.0
            if tab_terms and vocab:
                overlap = sum(1 for term in set(tab_terms) if term in vocab)
                context_boost = min(0.06, overlap * 0.01)

            score = (
                0.30 * emb_top
                + 0.10 * emb_avg
                + 0.12 * emb_profile
                + 0.16 * lex
                + 0.10 * fb_sim
                + kw_signal
                + domain_boost
                + context_boost
                + (0.08 if fb_domain else 0.0)
            )
            score = clamp(score)
            scored.append(
                {
                    "id": project["id"],
                    "name": project["name"],
                    "score": score,
                    "eligible": eligible,
                    "terms": matched_terms,
                    "signals": {
                        "embedding_item": round(emb_top, 3),
                        "embedding_profile": round(emb_profile, 3),
                        "lexical": round(lex, 3),
                        "keywords": round(kw_signal, 3),
                        "matched_keywords": matched_keywords[:4],
                        "feedback": round(fb_sim, 3),
                        "domain_boost": round(domain_boost, 3),
                        "feedback_domain": fb_domain,
                    },
                }
            )

        eligible_rows = [row for row in scored if row["eligible"]]
        all_scores = {row["name"]: round(row["score"], 3) for row in scored}
        if not eligible_rows:
            return {
                "project_id": None, "project_name": None, "confidence": 0.0, "inbox": True,
                "reason": f"no project accepts automatic capture for source category '{category}'",
                "scores": all_scores, "margin": 0.0,
            }

        eligible_rows.sort(key=lambda row: row["score"], reverse=True)
        top = eligible_rows[0]
        second = eligible_rows[1] if len(eligible_rows) > 1 else None
        margin = top["score"] - (second["score"] if second else 0.0)
        if top["score"] < threshold:
            return {
                "project_id": None, "project_name": None, "confidence": round(top["score"], 3),
                "inbox": True,
                "reason": f"low confidence: best match {top['name']} scored {top['score']:.2f} < {threshold:.2f}",
                "suggested_project": top["name"],
                "scores": all_scores, "margin": round(margin, 3),
            }
        if margin < margin_threshold:
            other = second["name"] if second else "another project"
            return {
                "project_id": None, "project_name": None, "confidence": round(top["score"], 3),
                "inbox": True,
                "reason": f"ambiguous between {top['name']} and {other} (margin {margin:.2f} < {margin_threshold:.2f})",
                "suggested_project": top["name"],
                "scores": all_scores, "margin": round(margin, 3),
            }
        confidence = clamp(0.5 + margin * 1.6 + max(0.0, top["score"] - threshold) * 1.2, 0.51, 0.99)
        term_text = ("; matched terms: " + ", ".join(top["terms"])) if top["terms"] else ""
        return {
            "project_id": top["id"],
            "project_name": top["name"],
            "confidence": round(confidence, 3),
            "inbox": False,
            "reason": f"matched {top['name']} (score {top['score']:.2f}, margin {margin:.2f}){term_text}",
            "scores": all_scores,
            "margin": round(margin, 3),
        }

    def similarity_to_project(self, event_vec: list[float], project_id: str) -> float:
        """How close an event is to a single project's active memory (0..1)."""
        con = self.store._con()
        try:
            rows = con.execute(
                """SELECT e.vector FROM items i JOIN embeddings e ON e.item_id = i.id
                   WHERE i.project_id = ? AND i.superseded_by = ''""",
                (project_id,),
            ).fetchall()
            project = con.execute(
                "SELECT name, description, keywords FROM projects WHERE id = ?", (project_id,)
            ).fetchone()
        finally:
            con.close()
        best = 0.0
        for row in rows:
            vec = unpack_vector(row["vector"])
            if len(vec) == len(event_vec):
                best = max(best, cosine(event_vec, vec))
        if project:
            ptext = f"{project['name']} {project['description'] or ''} {project['keywords'] or ''}".strip()
            pvec = self.store.embedder.embed([ptext])[0]
            if len(pvec) == len(event_vec):
                best = max(best, cosine(event_vec, pvec))
        return clamp(best)
