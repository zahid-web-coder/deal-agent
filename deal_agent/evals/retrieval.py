"""Tests policy search on its own, so a wrong answer can be blamed on the search or on the model, not guessed at.

    python -m deal_agent.evals.retrieval                 word search only, no key
    python -m deal_agent.evals.retrieval --embeddings    word search and Gemini embeddings together
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
from pathlib import Path

from .. import env
from ..models import GEMINI_URL, ChatEmbedder
from ..policies import PolicySearch

FILE = Path(__file__).parent / "retrieval.jsonl"


async def score(search: PolicySearch) -> dict:
    questions = [json.loads(line) for line in FILE.read_text().splitlines() if line.strip()]
    places, missed = [], []
    for item in questions:
        found = [p.id for p in await search.search(item["q"], top=5)]
        place = found.index(item["want"]) + 1 if item["want"] in found else None
        places.append(place)
        if place is None or place > 3:
            missed.append({"question": item["q"], "wanted": item["want"], "found": found[:3]})
    total = len(questions)
    return {"questions": total, "first": sum(p == 1 for p in places) / total,
            "in_top_3": sum(p is not None and p <= 3 for p in places) / total,
            "mrr": sum(1 / p for p in places if p) / total, "missed": missed}


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--embeddings", action="store_true")
    args = parser.parse_args()
    env.load()
    embedder = ChatEmbedder("gemini-embedding-2", GEMINI_URL, os.environ["GEMINI_API_KEY"]) if args.embeddings else None
    result = asyncio.run(score(PolicySearch(embedder=embedder)))
    print(f"{result['questions']} questions: right passage first {result['first']:.0%}, in the top 3 "
          f"{result['in_top_3']:.0%}, MRR {result['mrr']:.2f}")
    for miss in result["missed"]:
        print("  missed:", miss["question"], "->", miss["wanted"], "| found", miss["found"])


if __name__ == "__main__":
    main()
