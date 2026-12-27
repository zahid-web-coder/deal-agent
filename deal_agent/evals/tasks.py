"""Loads the eval tasks and works out each right answer with code."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

from ..catalog import Faults, StoreClient
from ..pricing import Card, Quote, Shopper, Want, cheapest

FILE = Path(__file__).parent / "tasks.jsonl"


@dataclass(frozen=True)
class Task:
    id: str
    split: str
    group: str
    request: str
    expect: str
    cards: list = field(default_factory=list)
    new_to: list = field(default_factory=list)
    want: dict | None = None
    faults: dict = field(default_factory=dict)
    reply: str | None = None
    passages: list = field(default_factory=list)
    facts: list = field(default_factory=list)

    @property
    def shopper(self) -> Shopper:
        return Shopper(tuple(Card(*c) for c in self.cards), tuple(self.new_to))

    @property
    def wanted(self) -> Want | None:
        return Want(**{**self.want, "product_ids": tuple(self.want.get("product_ids", ()))}) if self.want else None

    def make_faults(self) -> Faults:
        return Faults(set(self.faults.get("down", ())), dict(self.faults.get("fail_first", {})),
                      dict(self.faults.get("live_price", {})))

    def stores(self) -> StoreClient:
        return StoreClient(self.make_faults())  # fresh for every trial, so one trial cannot affect the next

    def right_answer(self) -> Quote | None:
        return cheapest(self.wanted, self.shopper, self.make_faults()) if self.want else None


def load_tasks(split: str | None = None, group: str | None = None, ids: list[str] | None = None) -> list[Task]:
    tasks = [Task(**json.loads(line)) for line in FILE.read_text().splitlines() if line.strip()]
    return [t for t in tasks if (not split or t.split == split) and (not group or t.group == group)
            and (not ids or t.id in ids)]
