"""Scores one finished run with code. Only the result counts, not the path the agent took to get there."""

from __future__ import annotations

import re

from ..catalog import LISTINGS, PRODUCTS, STORES
from ..pricing import Card, OfferRejected, quote
from ..state import RunState
from .tasks import Task


def grade(task: Task, first: RunState, final: RunState) -> list[str]:
    """Returns the reasons it failed. An empty list is a pass. `first` is the run before any reply from the shopper."""
    if final.stop_reason:
        return [f"stopped: {final.stop_reason.split(':')[0]}"]
    if task.expect == "question":
        if first.status != "needs_input":
            return ["did not ask"]
        return _deal(task, final)
    if first.status == "needs_input":
        return ["asked needlessly"]
    kind = (final.answer or {}).get("kind")
    if kind != task.expect:
        return [f"answered {kind}, expected {task.expect}"]
    if task.expect == "deal":
        return _deal(task, final)
    if task.expect == "info":
        return _info(task, final)
    return []


def _deal(task: Task, state: RunState) -> list[str]:
    deal, right = (state.answer or {}).get("deal"), task.right_answer()
    if not deal:
        return [f"answered {(state.answer or {}).get('kind')}, expected deal"]
    problems = []
    if not task.wanted.fits_product(deal["product_id"]):
        problems.append("wrong product")
    elif task.want.get("max_delivery_days") and deal["delivery_days"] > task.want["max_delivery_days"]:
        problems.append("too slow to arrive")
    elif deal["final_price"] > right.final_price:
        problems.append("not the cheapest")
    if not _price_is_real(task, deal):
        problems.append("price is not real")
    category = PRODUCTS[deal["product_id"]].category
    down = {s.name for s in STORES if s.name in task.faults.get("down", ()) and category in s.categories}
    if any(name not in " ".join(state.answer["notes"]) for name in down):
        problems.append("hid a store failure")
    return problems


def _price_is_real(task: Task, deal: dict) -> bool:
    """Price the same offers again from scratch, without using anything the agent said."""
    listing, payment = LISTINGS[deal["listing_id"]], deal.get("payment") or ""
    card = next((c for c in task.shopper.cards if payment == f"{c.bank} {c.card_type} card"), None)
    if payment.endswith(" card") and "gift" not in payment and card is None:
        return False
    try:
        again = quote(listing, task.shopper, coupon_code=deal.get("coupon_code"), card=card and Card(card.bank, card.card_type),
                      gift_card="gift card" in payment, price=task.faults.get("live_price", {}).get(listing.id))
    except OfferRejected:
        return False
    return again.final_price == deal["final_price"]


def _info(task: Task, state: RunState) -> list[str]:
    problems = []
    if not set(task.passages) & set(state.answer.get("citations", [])):
        problems.append("cited the wrong passage")
    if any(not re.search(fact, state.answer["message"], re.IGNORECASE) for fact in task.facts):
        problems.append("missed the key fact")
    return problems
