"""The knowledge base: the control catalog plus the reference clause library."""

from __future__ import annotations

import re
from dataclasses import dataclass
from functools import lru_cache
from importlib import resources

from ai_compliance_agent.controls import (
    SOC2_COMMON_CRITERIA_CONTROLS,
    control_search_text,
)
from ai_compliance_agent.rag.retriever import HybridRetriever, IndexDoc

_HEADING_RE = re.compile(r"^## (KB-[A-Z]+-\d+) \| (.+?) \| (.+)$", re.MULTILINE)


@dataclass(frozen=True)
class ReferenceClause:
    id: str
    title: str
    control_ids: tuple[str, ...]
    text: str


@lru_cache
def load_reference_clauses() -> tuple[ReferenceClause, ...]:
    raw = (
        resources.files("ai_compliance_agent")
        .joinpath("knowledge/reference_clauses.md")
        .read_text(encoding="utf-8")
    )
    matches = list(_HEADING_RE.finditer(raw))
    clauses = []
    for index, match in enumerate(matches):
        end = matches[index + 1].start() if index + 1 < len(matches) else len(raw)
        body = raw[match.end() : end].strip()
        controls = tuple(c.strip() for c in match.group(3).split(","))
        clauses.append(ReferenceClause(match.group(1), match.group(2).strip(), controls, body))
    return tuple(clauses)


@lru_cache
def reference_index() -> dict[str, ReferenceClause]:
    return {clause.id: clause for clause in load_reference_clauses()}


def build_knowledge_docs() -> list[IndexDoc]:
    docs = [
        IndexDoc(
            id=control.control_id,
            text=control_search_text(control),
            metadata={"kind": "control", "name": control.name, "category": control.category},
        )
        for control in SOC2_COMMON_CRITERIA_CONTROLS
    ]
    docs.extend(
        IndexDoc(
            id=clause.id,
            text=f"{clause.title}. {clause.text}",
            metadata={"kind": "reference", "name": clause.title, "controls": ",".join(clause.control_ids)},
        )
        for clause in load_reference_clauses()
    )
    return docs


_retriever: HybridRetriever | None = None


def get_knowledge_retriever() -> HybridRetriever:
    """Built once per process; the catalog does not change at runtime."""

    global _retriever
    if _retriever is None:
        _retriever = HybridRetriever(build_knowledge_docs())
    return _retriever


def reset_knowledge_retriever() -> None:
    global _retriever
    if _retriever is not None:
        _retriever.close()
    _retriever = None
