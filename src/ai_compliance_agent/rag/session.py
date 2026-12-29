"""Per-run document retrievers.

A retriever holds a Chroma collection, which cannot live in the checkpointed state. It is
rebuilt from the chunks in the state when needed and cached here by run ID.
"""

from __future__ import annotations

import threading
from collections import OrderedDict

from ai_compliance_agent.rag.retriever import HybridRetriever, IndexDoc

_MAX_RUNS = 8
_lock = threading.Lock()
_cache: OrderedDict[str, tuple[str, HybridRetriever]] = OrderedDict()


def get_document_retriever(run_id: str, sha256: str, chunks: list[dict]) -> HybridRetriever:
    with _lock:
        cached = _cache.get(run_id)
        if cached and cached[0] == sha256:
            _cache.move_to_end(run_id)
            return cached[1]
    retriever = HybridRetriever(
        [IndexDoc(id=c["id"], text=c["text"], metadata={"kind": "chunk", "start": c["start"]}) for c in chunks]
    )
    with _lock:
        previous = _cache.pop(run_id, None)
        if previous:
            previous[1].close()
        _cache[run_id] = (sha256, retriever)
        while len(_cache) > _MAX_RUNS:
            _, (_, evicted) = _cache.popitem(last=False)
            evicted.close()
    return retriever


def release_document_retriever(run_id: str) -> None:
    with _lock:
        cached = _cache.pop(run_id, None)
    if cached:
        cached[1].close()
