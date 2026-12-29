"""Embedding port with two adapters, chosen explicitly by EMBEDDING_PROVIDER.

minilm   all-MiniLM-L6-v2 (384 dims) through Chroma's ONNX runtime. Real semantic vectors.
         Downloads the model once on first use.
hashing  Feature hashing of word and bigram stems. No download, fully deterministic, so the
         test suite and air-gapped demos behave the same every time. It captures lexical
         overlap, not meaning, and is labelled as such everywhere it is reported.
"""

from __future__ import annotations

import hashlib
import math
from typing import Protocol

from ai_compliance_agent.config import get_settings
from ai_compliance_agent.text_utils import tokenize


class Embedder(Protocol):
    name: str
    dim: int

    def embed(self, texts: list[str]) -> list[list[float]]: ...


class HashingEmbedder:
    name = "hashing"

    def __init__(self, dim: int = 384) -> None:
        self.dim = dim

    def _features(self, text: str) -> list[str]:
        tokens = tokenize(text)
        return tokens + [f"{a}_{b}" for a, b in zip(tokens, tokens[1:], strict=False)]

    def _embed_one(self, text: str) -> list[float]:
        vector = [0.0] * self.dim
        for feature in self._features(text):
            digest = hashlib.md5(feature.encode("utf-8")).digest()  # noqa: S324 - not security
            bucket = int.from_bytes(digest[:4], "little") % self.dim
            sign = 1.0 if digest[4] & 1 else -1.0
            vector[bucket] += sign
        vector = [math.copysign(math.log1p(abs(v)), v) for v in vector]
        norm = math.sqrt(sum(v * v for v in vector))
        return [v / norm for v in vector] if norm else vector

    def embed(self, texts: list[str]) -> list[list[float]]:
        return [self._embed_one(text) for text in texts]


class MiniLMEmbedder:
    name = "minilm"
    dim = 384

    def __init__(self) -> None:
        from chromadb.utils import embedding_functions

        self._fn = embedding_functions.DefaultEmbeddingFunction()

    def embed(self, texts: list[str]) -> list[list[float]]:
        try:
            return [list(map(float, vector)) for vector in self._fn(texts)]
        except Exception as exc:  # download blocked, corrupt cache, missing onnxruntime
            raise RuntimeError(
                "EMBEDDING_PROVIDER=minilm could not load all-MiniLM-L6-v2 "
                f"({type(exc).__name__}: {exc}). Check internet access for the first download, "
                "or set EMBEDDING_PROVIDER=hashing to run offline."
            ) from exc


_CACHE: dict[str, Embedder] = {}


def get_embedder(provider: str | None = None) -> Embedder:
    """Explicit selection. A failing provider raises; it is never swapped for another."""

    provider = provider or get_settings().embedding_provider
    if provider not in _CACHE:
        if provider == "hashing":
            _CACHE[provider] = HashingEmbedder()
        elif provider == "minilm":
            _CACHE[provider] = MiniLMEmbedder()
        else:
            raise RuntimeError("EMBEDDING_PROVIDER must be 'minilm' or 'hashing'.")
    return _CACHE[provider]
