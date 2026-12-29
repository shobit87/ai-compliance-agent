"""BM25 (Okapi) keyword ranking. Small enough to read in one sitting and explain."""

from __future__ import annotations

import math
from collections import Counter

from ai_compliance_agent.text_utils import tokenize


class BM25Index:
    def __init__(self, documents: list[str], *, k1: float = 1.5, b: float = 0.75) -> None:
        self.k1 = k1
        self.b = b
        self._tokens = [tokenize(doc) for doc in documents]
        self._lengths = [len(tokens) for tokens in self._tokens]
        self._avg_length = (sum(self._lengths) / len(self._lengths)) if self._lengths else 0.0
        self._term_freqs = [Counter(tokens) for tokens in self._tokens]
        doc_freq: Counter[str] = Counter()
        for tokens in self._tokens:
            doc_freq.update(set(tokens))
        total = len(documents)
        # +1 inside the log keeps IDF positive for terms that appear in most documents.
        self._idf = {
            term: math.log(1 + (total - freq + 0.5) / (freq + 0.5)) for term, freq in doc_freq.items()
        }

    def __len__(self) -> int:
        return len(self._tokens)

    def score(self, query: str) -> list[float]:
        terms = tokenize(query)
        scores = [0.0] * len(self._tokens)
        if not terms or not self._avg_length:
            return scores
        for index, freqs in enumerate(self._term_freqs):
            norm = self.k1 * (1 - self.b + self.b * self._lengths[index] / self._avg_length)
            total = 0.0
            for term in terms:
                tf = freqs.get(term, 0)
                if tf:
                    total += self._idf.get(term, 0.0) * tf * (self.k1 + 1) / (tf + norm)
            scores[index] = total
        return scores

    def search(self, query: str, k: int = 10) -> list[tuple[int, float]]:
        scores = self.score(query)
        ranked = sorted(range(len(scores)), key=lambda i: scores[i], reverse=True)
        return [(i, scores[i]) for i in ranked[:k] if scores[i] > 0]
