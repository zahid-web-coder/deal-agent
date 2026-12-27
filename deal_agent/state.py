"""Everything a run knows. It is saved after every step, so a crash or a question to the user can be picked up later."""

from __future__ import annotations

import uuid
from dataclasses import asdict, dataclass, field, fields

from .pricing import Card, Shopper


@dataclass
class RunState:
    request: str
    shopper: Shopper = field(default_factory=Shopper)
    run_id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])
    status: str = "running"  # running, needs_input, done, stopped
    messages: list[dict] = field(default_factory=list)
    step: int = 0
    tool_calls: int = 0
    active_s: float = 0.0  # working time only; waiting for the user does not count
    cost_usd: float = 0.0
    cost_known: bool = True  # False once a call used a model with no known price: never report that as free
    tokens_in: int = 0
    tokens_out: int = 0
    # Evidence: what the tools really returned. The final answer is checked against this, not against the model's word.
    products_seen: dict[str, dict] = field(default_factory=dict)
    listings_seen: list[str] = field(default_factory=list)
    quotes: dict[str, dict] = field(default_factory=dict)
    passages: dict[str, str] = field(default_factory=dict)
    amounts_seen: list[int] = field(default_factory=list)
    unavailable: list[str] = field(default_factory=list)
    calls_made: dict[str, int] = field(default_factory=dict)
    call_results: dict[str, str] = field(default_factory=dict)
    rejected_answers: int = 0
    chosen_quote: str | None = None  # the last quote the model picked that passed the checks
    plain_replies: int = 0
    answer: dict | None = None
    stop_reason: str | None = None

    def as_dict(self) -> dict:
        # Not asdict(): that copies the whole history on every step, which the load test showed to be the slowest part.
        return {f.name: getattr(self, f.name) for f in fields(self)} | {"shopper": asdict(self.shopper)}

    @classmethod
    def from_dict(cls, data: dict) -> RunState:
        shopper = data.pop("shopper")
        return cls(shopper=Shopper(tuple(Card(**c) for c in shopper["cards"]), tuple(shopper["new_to"])), **data)
