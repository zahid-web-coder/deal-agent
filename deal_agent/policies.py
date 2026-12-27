"""Search over store policies (the RAG part): split by heading, rank by words, optionally add embeddings.

Word search (BM25) runs with no key. When an embedder is given, both rankings are merged by rank, because their scores
are on different scales and cannot be added.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

FOLDER = Path(__file__).parent / "data" / "policies"
_STOP = frozenset(re.findall(r"\w+", """
    a an and any are as at be before after by can do does for from has have how i if in is it its me my of on or that
    the then there this to was what when which will with you your"""))


@dataclass(frozen=True)
class Passage:
    id: str
    store: str
    title: str
    text: str

    @property
    def search_text(self) -> str:
        return f"{self.store} {self.title}\n{self.text}"  # a passage on its own must still say which store it is about


class Embedder(Protocol):
    async def embed(self, texts: list[str]) -> list[list[float]]: ...


def words(text: str) -> list[str]:
    found = re.findall(r"[a-z]+|\d+", text.lower())  # "8GB" and "8 GB" must be the same two words
    return [_stem(w) for w in found if w not in _STOP]


def _stem(word: str) -> str:
    for ending in ("ies", "ing", "ed", "es", "s"):
        if word.endswith(ending) and len(word) - len(ending) >= 3:
            return word[: -len(ending)] + ("y" if ending == "ies" else "")
    return word


def load_passages(folder: Path = FOLDER) -> list[Passage]:
    passages = []
    for path in sorted(folder.glob("*.md")):
        store, *sections = re.split(r"^#{1,2} ", path.read_text(), flags=re.MULTILINE)[1:]
        for section in sections:
            title, _, text = section.partition("\n")
            slug = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")
            passages.append(Passage(f"{path.stem}/{slug}", store.strip(), title.strip(), text.strip()))
    return passages


class PolicySearch:
    def __init__(self, passages: list[Passage] | None = None, embedder: Embedder | None = None):
        self.passages = passages if passages is not None else load_passages()
        self.embedder = embedder
        self._vectors: list[list[float]] | None = None
        self._counts = [Counter(words(p.search_text)) for p in self.passages]
        self._lengths = [sum(c.values()) for c in self._counts]
        self._average = sum(self._lengths) / max(len(self._lengths), 1)
        self._in_docs = Counter(word for counts in self._counts for word in counts)

    def _bm25(self, query: str, k1: float = 1.5, b: float = 0.75) -> list[float]:
        scores = []
        for counts, length in zip(self._counts, self._lengths):
            score = 0.0
            for word in set(words(query)):
                if tf := counts.get(word, 0):
                    idf = math.log(1 + (len(self.passages) - self._in_docs[word] + 0.5) / (self._in_docs[word] + 0.5))
                    score += idf * tf * (k1 + 1) / (tf + k1 * (1 - b + b * length / self._average))
            scores.append(score)
        return scores

    async def search(self, query: str, store: str | None = None, top: int = 3) -> list[Passage]:
        named = {p.store.lower() for p in self.passages if p.store.lower() in query.lower()}
        store = store or (named.pop() if len(named) == 1 else None)  # "a refund from NovaKart" means NovaKart's rules
        allowed = [i for i, p in enumerate(self.passages) if store is None or p.store.lower() == store.lower()]
        by_words = self._bm25(query)
        rankings = [sorted((i for i in allowed if by_words[i] > 0), key=lambda i: -by_words[i])]
        if self.embedder:
            if self._vectors is None:
                self._vectors = await self.embedder.embed([p.search_text for p in self.passages])
            [query_vector] = await self.embedder.embed([query])
            by_meaning = [_cosine(query_vector, v) for v in self._vectors]
            rankings.append(sorted(allowed, key=lambda i: -by_meaning[i])[:10])
        merged: Counter = Counter()
        for ranking in rankings:
            for position, index in enumerate(ranking):
                merged[index] += 1 / (60 + position)
        return [self.passages[i] for i, _ in merged.most_common(top)]


def _cosine(a: list[float], b: list[float]) -> float:
    size = math.sqrt(sum(x * x for x in a)) * math.sqrt(sum(x * x for x in b))
    return sum(x * y for x, y in zip(a, b)) / size if size else 0.0
