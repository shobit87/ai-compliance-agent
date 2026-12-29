"""Hybrid retrieval: BM25 and vector search fused with Reciprocal Rank Fusion.

Why hybrid. Compliance text is full of exact terms (control IDs, "rollback", "CAB") where
keyword search is hard to beat, and of paraphrase ("changes are signed off by a second
person") where only vectors help. RRF combines the two rankings without having to put
BM25 scores and cosine similarities on a common scale.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Literal

from ai_compliance_agent.rag.bm25 import BM25Index
from ai_compliance_agent.rag.embeddings import Embedder, get_embedder
from ai_compliance_agent.rag.vector_store import VectorIndex

RRF_K = 60
SearchMode = Literal["hybrid", "bm25", "vector"]


@dataclass(frozen=True)
class IndexDoc:
    id: str
    text: str
    metadata: dict = field(default_factory=dict)


@dataclass(frozen=True)
class RetrievalHit:
    id: str
    text: str
    score: float
    bm25_rank: int | None
    vector_rank: int | None
    bm25_score: float
    vector_score: float
    metadata: dict

    def to_dict(self, *, with_text: bool = True) -> dict:
        data = asdict(self)
        data["score"] = round(self.score, 5)
        data["bm25_score"] = round(self.bm25_score, 4)
        data["vector_score"] = round(self.vector_score, 4)
        if not with_text:
            data.pop("text")
        return data


def reciprocal_rank_fusion(rankings: list[list[str]], k: int = RRF_K) -> dict[str, float]:
    """score(d) = sum over rankings of 1 / (k + rank of d in that ranking)."""

    scores: dict[str, float] = {}
    for ranking in rankings:
        for rank, doc_id in enumerate(ranking, start=1):
            scores[doc_id] = scores.get(doc_id, 0.0) + 1.0 / (k + rank)
    return scores


class HybridRetriever:
    def __init__(self, docs: list[IndexDoc], embedder: Embedder | None = None) -> None:
        self._docs = {doc.id: doc for doc in docs}
        self._order = [doc.id for doc in docs]
        self._embedder = embedder or get_embedder()
        self._bm25 = BM25Index([doc.text for doc in docs])
        self._vectors = VectorIndex(self._embedder)
        self._vectors.add(
            ids=self._order,
            texts=[doc.text for doc in docs],
            metadatas=[{"kind": str(doc.metadata.get("kind", "text"))} for doc in docs],
        )

    @property
    def embedder_name(self) -> str:
        return self._embedder.name

    def __len__(self) -> int:
        return len(self._order)

    def search(
        self,
        query: str,
        k: int = 5,
        *,
        mode: SearchMode = "hybrid",
        kind: str | None = None,
        depth: int = 20,
    ) -> list[RetrievalHit]:
        if not self._order or not query.strip():
            return []
        # Small corpora are ranked exhaustively, which also makes results repeatable
        # (HNSW is approximate when asked for only the top few).
        depth = len(self._order) if len(self._order) <= 256 else max(depth, k)
        bm25 = [(self._order[i], s) for i, s in self._bm25.search(query, depth)]
        vector = self._vectors.search(query, depth)
        if kind:
            bm25 = [(i, s) for i, s in bm25 if self._docs[i].metadata.get("kind") == kind]
            vector = [(i, s) for i, s in vector if self._docs[i].metadata.get("kind") == kind]

        bm25_rank = {doc_id: rank for rank, (doc_id, _) in enumerate(bm25, start=1)}
        vector_rank = {doc_id: rank for rank, (doc_id, _) in enumerate(vector, start=1)}
        bm25_score = dict(bm25)
        vector_score = dict(vector)

        if mode == "bm25":
            fused = reciprocal_rank_fusion([[d for d, _ in bm25]])
        elif mode == "vector":
            fused = reciprocal_rank_fusion([[d for d, _ in vector]])
        else:
            fused = reciprocal_rank_fusion([[d for d, _ in bm25], [d for d, _ in vector]])

        ranked = sorted(fused.items(), key=lambda item: (-item[1], self._order.index(item[0])))
        return [
            RetrievalHit(
                id=doc_id,
                text=self._docs[doc_id].text,
                score=score,
                bm25_rank=bm25_rank.get(doc_id),
                vector_rank=vector_rank.get(doc_id),
                bm25_score=bm25_score.get(doc_id, 0.0),
                vector_score=vector_score.get(doc_id, 0.0),
                metadata=self._docs[doc_id].metadata,
            )
            for doc_id, score in ranked[:k]
        ]

    def close(self) -> None:
        self._vectors.close()
