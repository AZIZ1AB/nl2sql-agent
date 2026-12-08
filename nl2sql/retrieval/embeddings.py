"""Embedding backends. Any LangChain `Embeddings` object works; a hashing embedder
is provided for offline tests and as a zero-cost baseline."""
from __future__ import annotations

import hashlib
import math
from typing import Protocol

from ..schema.naming import expanded_tokens


class Embedder(Protocol):
    dim: int

    def embed_documents(self, texts: list[str]) -> list[list[float]]: ...
    def embed_query(self, text: str) -> list[float]: ...


class LangChainEmbedder:
    """Adapter around langchain_core.embeddings.Embeddings (OpenAI, Vertex, HF, ...)."""

    def __init__(self, embeddings, dim: int):
        self.inner, self.dim = embeddings, dim

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        out: list[list[float]] = []
        for i in range(0, len(texts), 256):   # batch for massive schemas
            out.extend(self.inner.embed_documents(texts[i:i + 256]))
        return out

    def embed_query(self, text: str) -> list[float]:
        return self.inner.embed_query(text)


class HashingEmbedder:
    """Deterministic bag of (expanded) tokens + char trigrams, hashed to `dim` buckets."""

    def __init__(self, dim: int = 512):
        self.dim = dim

    def _vec(self, text: str) -> list[float]:
        v = [0.0] * self.dim
        feats = []
        for tok in expanded_tokens(text):
            feats.append(("w", tok, 1.0))
            padded = f"#{tok}#"
            feats.extend(("c", padded[i:i + 3], 0.3) for i in range(len(padded) - 2))
        for kind, f, w in feats:
            h = int.from_bytes(hashlib.blake2b(f"{kind}:{f}".encode(), digest_size=8).digest(), "big")
            v[h % self.dim] += w if (h >> 63) & 1 else -w
        n = math.sqrt(sum(x * x for x in v)) or 1.0
        return [x / n for x in v]

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return [self._vec(t) for t in texts]

    def embed_query(self, text: str) -> list[float]:
        return self._vec(text)
