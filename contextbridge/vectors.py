"""Vector packing and comparison helpers."""

from __future__ import annotations

import math
from array import array

from .textutil import cosine, clamp  # re-exported for convenience


def pack_vector(vec: list[float]) -> tuple[bytes, float]:
    """Return (normalised float32 blob, original norm)."""
    norm = math.sqrt(sum(v * v for v in vec)) or 1.0
    return array("f", [v / norm for v in vec]).tobytes(), norm


def unpack_vector(blob: bytes) -> list[float]:
    a = array("f")
    a.frombytes(blob)
    return list(a)


def embed_one(embedder, text: str) -> list[float]:
    return embedder.embed([text])[0]


def similarity(a: list[float], b: list[float]) -> float:
    return cosine(a, b)


__all__ = ["pack_vector", "unpack_vector", "embed_one", "similarity", "cosine", "clamp"]
