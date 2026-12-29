"""Thin Chroma wrapper. We compute embeddings ourselves and hand Chroma the vectors."""

from __future__ import annotations

import uuid

import chromadb

from ai_compliance_agent.rag.embeddings import Embedder

_client: chromadb.ClientAPI | None = None


def _get_client() -> chromadb.ClientAPI:
    global _client
    if _client is None:
        _client = chromadb.EphemeralClient()
    return _client


class VectorIndex:
    """One cosine-similarity collection. In memory: an index lives as long as its run."""

    def __init__(self, embedder: Embedder, name: str | None = None) -> None:
        self._embedder = embedder
        self.name = name or f"idx-{uuid.uuid4().hex[:12]}"
        self._collection = _get_client().create_collection(
            name=self.name,
            embedding_function=None,
            configuration={"hnsw": {"space": "cosine"}},
        )
        self._count = 0

    def add(self, ids: list[str], texts: list[str], metadatas: list[dict] | None = None) -> None:
        if not ids:
            return
        self._collection.add(
            ids=ids,
            embeddings=self._embedder.embed(texts),
            documents=texts,
            metadatas=metadatas or [{"kind": "text"} for _ in ids],
        )
        self._count += len(ids)

    def search(self, query: str, k: int = 10) -> list[tuple[str, float]]:
        """Return (id, cosine similarity) best first."""

        if not self._count:
            return []
        result = self._collection.query(
            query_embeddings=self._embedder.embed([query]), n_results=min(k, self._count)
        )
        ids = result["ids"][0]
        distances = result["distances"][0]
        return [(doc_id, 1.0 - float(dist)) for doc_id, dist in zip(ids, distances, strict=False)]

    def close(self) -> None:
        try:
            _get_client().delete_collection(self.name)
        except Exception:  # pragma: no cover - already gone
            pass
