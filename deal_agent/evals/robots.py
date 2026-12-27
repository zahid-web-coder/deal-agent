"""Agents with no AI. They test the tests.

Reference already knows the right answer, so it must pass every task. If it cannot, the task or a grader is broken.
ListedPrice does what many shoppers do: go to the store with the lowest listed price, then use its best offers.
AlwaysRefuses never finds anything. Both must score badly.
"""

from __future__ import annotations

import json

from ..catalog import LISTINGS, PRODUCTS
from ..models import Reply, Usage
from ..pricing import best_quote
from .tasks import Task

FACTS = {
    "techtown/opened-earphones-and-earbuds": "Yes, within 7 days, if the ear tips are unused.",
    "novakart/refund-time": "It takes 5 to 7 working days.",
    "techtown/price-drop-protection": "Yes, you can claim the difference as store credit within 7 days.",
    "megabasket/gift-cards": "No, they cannot be used on the same order.",
    "dailyden/shoes": "The first exchange is free.",
    "novakart/cash-on-delivery": "No. Cash on delivery is only for orders up to 20,000 rupees.",
}


def _calls(*calls: tuple[str, dict]) -> dict:
    return {"role": "assistant", "content": None, "tool_calls": [
        {"id": f"call-{name}-{i}", "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}
        for i, (name, args) in enumerate(calls)]}


class _Robot:
    name = "robot"

    def __init__(self, task: Task):
        self.task, self.plan = task, None

    async def complete(self, messages, tools, timeout_s) -> Reply:
        self.plan = self.plan or self.steps()
        return Reply(_calls(*self.plan.pop(0)), self.name, Usage(0, 0, 0, 0.0))

    def pick(self):
        raise NotImplementedError

    def deal_steps(self) -> list[list[tuple[str, dict]]]:
        q = self.pick()
        listing = LISTINGS[q["listing_id"]]
        return [[("search_products", {"category": PRODUCTS[listing.product_id].category})],
                [("get_listings", {"product_id": listing.product_id})],
                [("calculate_final_price", q)],
                [("submit_answer", {"kind": "deal", "quote_id": "Q1", "message": f"Buy it at {listing.store}."})]]


class Reference(_Robot):
    name = "reference"

    def pick(self) -> dict:
        return self.as_call(self.task.right_answer())

    @staticmethod
    def as_call(q) -> dict:
        offers = {"coupon_code": q.coupon_code} if q.coupon_code else {}
        if q.payment and "gift card" in q.payment:
            offers["use_gift_card"] = True
        elif q.payment:
            bank, card_type, _ = q.payment.rsplit(" ", 2)
            offers |= {"card_bank": bank, "card_type": card_type}
        return {"listing_id": q.listing_id, **offers}

    def steps(self):
        task = self.task
        if task.expect == "deal":
            return self.deal_steps()
        if task.expect == "question":
            return [[("ask_user", {"question": "Which UK size do you wear?"})], *self.deal_steps()]
        if task.expect == "info":
            message = FACTS[task.passages[0]]
            return [[("search_policies", {"query": task.request})],
                    [("submit_answer", {"kind": "info", "message": message, "citations": task.passages})]]
        looks = [[("search_products", {})]] if task.expect == "no_match" else []
        return [*looks, [("submit_answer", {"kind": task.expect, "message": "Nothing fits what you asked for."})]]


class ListedPrice(Reference):
    name = "listed-price"

    def pick(self) -> dict:
        task = self.task
        fits = [l for l in LISTINGS.values() if l.in_stock and task.wanted.fits_product(l.product_id)
                and l.store not in task.faults.get("down", ())]
        return self.as_call(best_quote(min(fits, key=lambda l: l.price), task.shopper))


class AlwaysRefuses(_Robot):
    name = "always-refuses"

    def steps(self):
        return [[("search_products", {})], [("submit_answer", {"kind": "no_match", "message": "I found nothing."})]]


ROBOTS = {robot.name: robot for robot in (Reference, ListedPrice, AlwaysRefuses)}
