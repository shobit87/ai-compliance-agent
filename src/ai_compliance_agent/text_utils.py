"""Small, dependency-free text helpers shared by retrieval, matching and grounding."""

from __future__ import annotations

import re
from dataclasses import dataclass

_TOKEN_RE = re.compile(r"[a-z0-9]+")
_LINE_RE = re.compile(r"[^\n]+")
_SENTENCE_RE = re.compile(r".+?(?:[.!?](?=\s|$)|$)")

STOPWORDS = frozenset(
    """a an and are as at be been but by for from has have if in into is it its of on or
    our shall should that the their them there these they this to was were will with within
    must may can all any each every not no such than then so we you your""".split()
)

_SUFFIXES = (
    "izations", "ization", "izing", "ized", "izes", "ize", "ations", "ation", "ements",
    "ement", "ments", "ment", "ings", "ing", "ives", "ive", "als", "al", "ers", "er", "ed",
)
_SIBILANT_ENDINGS = ("s", "x", "z", "ch", "sh")


def stem(token: str) -> str:
    """Light suffix stripper, enough to line up approval/approved/approves or change/changes.

    It is a heuristic, not a linguistic stemmer. It only has to be consistent, because the
    same function is applied to the document and to the catalog phrases it is matched with.
    """

    if len(token) <= 3:
        return token
    if token.endswith("ies") and len(token) > 4:
        token = token[:-3] + "y"
    elif token.endswith("es") and token[:-2].endswith(_SIBILANT_ENDINGS) and len(token) > 5:
        token = token[:-2]
    elif token.endswith("s") and not token.endswith("ss"):
        token = token[:-1]
    for suffix in _SUFFIXES:
        if token.endswith(suffix) and len(token) - len(suffix) >= 3:
            token = token[: -len(suffix)]
            break
    if token.endswith("e") and len(token) > 4:
        token = token[:-1]
    return token


def tokenize(text: str, *, drop_stopwords: bool = True) -> list[str]:
    tokens = _TOKEN_RE.findall(text.lower())
    if drop_stopwords:
        tokens = [t for t in tokens if t not in STOPWORDS]
    return [stem(t) for t in tokens]


def stem_set(text: str) -> set[str]:
    """Stems plus joined neighbours, so 'roll back' also matches 'rollback'."""

    raw = _TOKEN_RE.findall(text.lower())
    stems = {stem(t) for t in raw}
    stems.update(stem(a + b) for a, b in zip(raw, raw[1:], strict=False))
    return stems


@dataclass(frozen=True)
class Span:
    text: str
    start: int
    end: int


def split_sentences(text: str) -> list[Span]:
    """Sentence spans with exact offsets: text[span.start:span.end] == span.text.

    A full stop ends a sentence only when whitespace or the end of the line follows, so
    "v0.3", "CC8.1" and "acme.example" stay in one piece.
    """

    spans: list[Span] = []
    for line in _LINE_RE.finditer(text):
        for match in _SENTENCE_RE.finditer(line.group(0)):
            raw = match.group(0)
            stripped = raw.strip()
            if len(stripped) < 3:
                continue
            lead = len(raw) - len(raw.lstrip())
            start = line.start() + match.start() + lead
            spans.append(Span(stripped, start, start + len(stripped)))
    return spans


def normalize_ws(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip().lower()


def locate_quote(quote: str, document: str) -> tuple[int, int] | None:
    """Find a quote in the document. Exact match first, then whitespace/case tolerant.

    Returns character offsets into the original document, or None when the quote is not
    there. This is the grounding check: a quote the model invented returns None.
    """

    quote = quote.strip().strip('"').strip("\u201c\u201d").strip()
    if len(quote) < 8:
        return None
    index = document.find(quote)
    if index >= 0:
        return index, index + len(quote)

    words = [re.escape(w) for w in quote.split()]
    if not words:
        return None
    pattern = re.compile(r"\s+".join(words), re.IGNORECASE)
    match = pattern.search(document)
    if match:
        return match.start(), match.end()
    return None


def token_overlap(a: str, b: str) -> float:
    """Share of a's content stems that also appear in b (0..1)."""

    left = set(tokenize(a))
    if not left:
        return 0.0
    return len(left & set(tokenize(b))) / len(left)
