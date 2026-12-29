"""Offset-preserving chunker.

Every chunk satisfies `text[chunk.start:chunk.end] == chunk.text`, which is what lets the
UI highlight evidence and lets the grounding check map a quote back to the document.
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass

_BLOCK_RE = re.compile(r"[^\n]+")


@dataclass(frozen=True)
class Chunk:
    id: str
    text: str
    start: int
    end: int
    source: str = "document"

    def to_dict(self) -> dict:
        return asdict(self)


def _blocks(text: str) -> list[tuple[int, int]]:
    spans = []
    for match in _BLOCK_RE.finditer(text):
        if match.group(0).strip():
            spans.append((match.start(), match.end()))
    return spans


def _split_long(start: int, end: int, text: str, max_chars: int, overlap: int) -> list[tuple[int, int]]:
    """Window a single oversized block, breaking on whitespace."""

    spans = []
    cursor = start
    while cursor < end:
        stop = min(cursor + max_chars, end)
        if stop < end:
            space = text.rfind(" ", cursor + max_chars // 2, stop)
            if space > cursor:
                stop = space
        spans.append((cursor, stop))
        if stop >= end:
            break
        cursor = max(stop - overlap, cursor + 1)
    return spans


def chunk_text(
    text: str, *, max_chars: int = 900, overlap: int = 150, source: str = "document"
) -> list[Chunk]:
    if not text or not text.strip():
        return []

    pieces: list[tuple[int, int]] = []
    for start, end in _blocks(text):
        if end - start > max_chars:
            pieces.extend(_split_long(start, end, text, max_chars, overlap))
        else:
            pieces.append((start, end))

    groups: list[tuple[int, int]] = []
    index = 0
    while index < len(pieces):
        group_start, group_end = pieces[index]
        last = index
        while last + 1 < len(pieces) and pieces[last + 1][1] - group_start <= max_chars:
            last += 1
            group_end = pieces[last][1]
        groups.append((group_start, group_end))
        if last + 1 >= len(pieces):
            break
        # Overlap: restart from the last block of this group when it is small enough.
        # Only when the tail can actually be joined with what follows; otherwise it would
        # come out again as a tiny duplicate chunk.
        tail_start, tail_end = pieces[last]
        fits_next = pieces[last + 1][1] - tail_start <= max_chars
        if last > index and tail_end - tail_start <= overlap and fits_next:
            index = last
        else:
            index = last + 1

    return [
        Chunk(id=f"{source}-{n:03d}", text=text[s:e], start=s, end=e, source=source)
        for n, (s, e) in enumerate(groups, start=1)
    ]
