"""Local embedding backends.

Three backends, chosen at runtime:

* ``model2vec`` - a static distilled model (default ``minishlab/potion-base-32M``).
  Real semantic vectors, ~60 MB, CPU only, no API key.
* ``sentence-transformers`` - ``all-MiniLM-L6-v2`` if the user already has it.
* ``hash`` - a zero-dependency hashed bag-of-words fallback. Lexical, not
  semantic; it exists so the tool still runs on a machine with no model
  installed and no network.

Selection order can be forced with ``CONTEXTBRIDGE_EMBEDDER`` =
``auto`` (default) | ``model2vec`` | ``sentence-transformers`` | ``hash``.
"""

from __future__ import annotations

import hashlib
import math
import os
import re

_WORD = re.compile(r"[a-z0-9]+")


class HashEmbedder:
    """Deterministic hashed bag-of-words with signed buckets (lexical only)."""

    name = "hash-lexical-256"

    def __init__(self, dim: int = 256) -> None:
        self.dim = dim

    def embed(self, texts: list[str]) -> list[list[float]]:
        return [self._one(t) for t in texts]

    def _one(self, text: str) -> list[float]:
        vec = [0.0] * self.dim
        words = _WORD.findall(text.lower())
        grams = list(words)
        grams.extend(f"{a} {b}" for a, b in zip(words, words[1:]))
        counts: dict[str, int] = {}
        for g in grams:
            counts[g] = counts.get(g, 0) + 1
        for gram, count in counts.items():
            h = int.from_bytes(
                hashlib.blake2b(gram.encode("utf-8"), digest_size=8).digest(), "big"
            )
            sign = 1.0 if (h >> 63) & 1 else -1.0
            vec[h % self.dim] += sign * (1.0 + math.log(count))
        norm = math.sqrt(sum(v * v for v in vec)) or 1.0
        return [v / norm for v in vec]


class Model2VecEmbedder:
    """Static embedding model from the ``model2vec`` package."""

    def __init__(self, model_name: str | None = None) -> None:
        from model2vec import StaticModel  # imported lazily

        self.model_name = model_name or os.environ.get(
            "CONTEXTBRIDGE_EMBED_MODEL", "minishlab/potion-base-32M"
        )
        self._model = StaticModel.from_pretrained(self.model_name)
        probe = self._encode(["probe"])
        self.dim = len(probe[0])
        self.name = f"model2vec:{self.model_name}"

    def _encode(self, texts: list[str]) -> list[list[float]]:
        try:
            out = self._model.encode(texts, show_progress_bar=False)
        except TypeError:  # older signature
            out = self._model.encode(texts)
        return [[float(x) for x in row] for row in out]

    def embed(self, texts: list[str]) -> list[list[float]]:
        return self._encode(list(texts))


class SentenceTransformerEmbedder:
    """``sentence-transformers`` backend, used only if it is already installed."""

    def __init__(self, model_name: str | None = None) -> None:
        from sentence_transformers import SentenceTransformer

        self.model_name = model_name or os.environ.get(
            "CONTEXTBRIDGE_EMBED_MODEL", "all-MiniLM-L6-v2"
        )
        self._model = SentenceTransformer(self.model_name)
        self.dim = int(self._model.get_sentence_embedding_dimension())
        self.name = f"st:{self.model_name}"

    def embed(self, texts: list[str]) -> list[list[float]]:
        out = self._model.encode(list(texts), normalize_embeddings=False)
        return [[float(x) for x in row] for row in out]


def load_embedder(prefer: str | None = None):
    """Return the best available embedder, or the hash fallback."""
    prefer = (prefer or os.environ.get("CONTEXTBRIDGE_EMBEDDER", "auto")).lower()
    order = {
        "auto": ["model2vec", "sentence-transformers", "hash"],
        "model2vec": ["model2vec", "hash"],
        "sentence-transformers": ["sentence-transformers", "hash"],
        "hash": ["hash"],
    }.get(prefer, ["model2vec", "sentence-transformers", "hash"])

    last_error: Exception | None = None
    for kind in order:
        try:
            if kind == "model2vec":
                return Model2VecEmbedder()
            if kind == "sentence-transformers":
                return SentenceTransformerEmbedder()
            return HashEmbedder()
        except Exception as exc:  # missing package, no network, bad model
            last_error = exc
            continue
    raise RuntimeError(f"no embedder available: {last_error}")
