"""Embedding backends.

Four backends, chosen at runtime:

* ``model2vec`` - a static distilled model (default ``minishlab/potion-base-32M``).
  Real semantic vectors, ~60 MB, CPU only, no API key.
* ``sentence-transformers`` - ``all-MiniLM-L6-v2`` if the user already has it.
* ``bedrock`` - Amazon Bedrock (Titan Text Embeddings v2 by default, or Cohere
  Embed). Optional: needs ``boto3`` and AWS credentials/model access; may incur
  per-token charges. Model and region come from ``CONTEXTBRIDGE_BEDROCK_MODEL``
  and ``CONTEXTBRIDGE_BEDROCK_REGION`` (then ``AWS_REGION``/``us-east-1``).
* ``hash`` - a zero-dependency hashed bag-of-words fallback. Lexical, not
  semantic; it exists so the tool still runs on a machine with no model
  installed and no network.

Selection order can be forced with ``CONTEXTBRIDGE_EMBEDDER`` =
``auto`` (default) | ``model2vec`` | ``sentence-transformers`` | ``hash`` |
``bedrock``. ``bedrock`` falls back to ``hash`` if boto3/credentials fail.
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


class BedrockEmbedder:
    """Amazon Bedrock embeddings backend (optional; needs boto3 + AWS credentials).

    Supports Amazon Titan Text Embeddings v1/v2 and Cohere Embed English/Multilingual.
    Selected with ``CONTEXTBRIDGE_EMBEDDER=bedrock``. Model id can be overridden with
    ``CONTEXTBRIDGE_BEDROCK_MODEL`` and the region with ``CONTEXTBRIDGE_BEDROCK_REGION``
    (falls back to ``AWS_REGION``/``AWS_DEFAULT_REGION`` then ``us-east-1``).

    No credentials are stored by ContextBridge; boto3 uses the standard AWS chain.
    """

    def __init__(
        self,
        model_id: str | None = None,
        region: str | None = None,
        client=None,
    ) -> None:
        self.model_id = (
            model_id
            or os.environ.get("CONTEXTBRIDGE_BEDROCK_MODEL")
            or "amazon.titan-embed-text-v2:0"
        ).strip() or "amazon.titan-embed-text-v2:0"
        self.region = (
            region
            or os.environ.get("CONTEXTBRIDGE_BEDROCK_REGION")
            or os.environ.get("AWS_REGION")
            or os.environ.get("AWS_DEFAULT_REGION")
            or "us-east-1"
        )
        if client is None:
            import boto3  # imported lazily; optional dependency

            client = boto3.client("bedrock-runtime", region_name=self.region)
        self._client = client
        self.name = f"bedrock:{self.model_id}"
        self.dim = 0
        probe = self._encode(["probe"])
        self.dim = len(probe[0])

    def _invoke(self, body: dict) -> dict:
        import json

        response = self._client.invoke_model(
            modelId=self.model_id,
            contentType="application/json",
            accept="application/json",
            body=json.dumps(body).encode("utf-8"),
        )
        raw = response.get("body")
        if hasattr(raw, "read"):
            raw = raw.read()
        if isinstance(raw, (bytes, bytearray)):
            raw = raw.decode("utf-8")
        if isinstance(raw, str):
            return json.loads(raw)
        return dict(raw or {})

    def _encode_one(self, text: str) -> list[float]:
        text = (text or "")[:8000]
        lowered = self.model_id.lower()
        if "cohere" in lowered:
            data = self._invoke({
                "texts": [text],
                "input_type": "search_document",
                "truncate": "END",
            })
            rows = data.get("embeddings") or []
            vec = rows[0] if rows else []
        else:
            body: dict = {"inputText": text}
            if "titan-embed-text-v2" in lowered:
                dims = os.environ.get("CONTEXTBRIDGE_BEDROCK_DIM")
                if dims:
                    try:
                        body["dimensions"] = int(dims)
                    except ValueError:
                        pass
                body["normalize"] = True
            data = self._invoke(body)
            vec = data.get("embedding") or []
        if not vec:
            raise RuntimeError(f"Bedrock model {self.model_id} returned no embedding")
        return [float(x) for x in vec]

    def _encode(self, texts: list[str]) -> list[list[float]]:
        return [self._encode_one(t) for t in texts]

    def embed(self, texts: list[str]) -> list[list[float]]:
        return self._encode(list(texts))


def load_embedder(prefer: str | None = None):
    """Return the best available embedder, or the hash fallback."""
    prefer = (prefer or os.environ.get("CONTEXTBRIDGE_EMBEDDER", "auto")).lower()
    order = {
        "auto": ["model2vec", "sentence-transformers", "hash"],
        "model2vec": ["model2vec", "hash"],
        "sentence-transformers": ["sentence-transformers", "hash"],
        "bedrock": ["bedrock", "hash"],
        "hash": ["hash"],
    }.get(prefer, ["model2vec", "sentence-transformers", "hash"])

    last_error: Exception | None = None
    for kind in order:
        try:
            if kind == "model2vec":
                return Model2VecEmbedder()
            if kind == "sentence-transformers":
                return SentenceTransformerEmbedder()
            if kind == "bedrock":
                return BedrockEmbedder()
            return HashEmbedder()
        except Exception as exc:  # missing package, no network, bad model
            last_error = exc
            continue
    raise RuntimeError(f"no embedder available: {last_error}")
