"""The tools the agent can use, and the checks around them.

Each tool has one job, checks its own inputs, returns only what is needed, and fails with a message the model can act on.
Nothing here can buy, pay or change anything, so the worst a tricked model can do is give a bad answer, and the answer
is checked too.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from .catalog import LISTINGS, PRODUCTS, STORES, Listing, StoreClient, StoreUnavailable
from .policies import PolicySearch, words
from .pricing import Card, OfferRejected, Quote, best_quote, quote
from .state import RunState

log = logging.getLogger("deal_agent")
Category = Literal["phone", "laptop", "audio", "shoes", "kitchen"]
StoreName = Literal["NovaKart", "MegaBasket", "TechTown", "DailyDen"]


class ToolProblem(Exception):
    """The call cannot be done as asked. The message is written for the model."""


class Args(BaseModel):
    model_config = ConfigDict(extra="forbid")


class SearchProducts(Args):
    query: str = Field("", description="Product name, brand or type, for example 'Nimbus Air 14' or 'air fryer'. For needs "
                       "such as '16GB or more' or a price limit, leave this empty, set the category, and check the specs.")
    category: Category | None = None


class GetListings(Args):
    product_id: str = Field(description="A product id from search_products, for example P07.")


class GetOffers(Args):
    store: StoreName


class CalculateFinalPrice(Args):
    listing_id: str = Field(description="A listing id from get_listings, for example P07-TE.")
    coupon_code: str | None = None
    card_bank: str | None = Field(None, description="Use a card the shopper has. Needs card_type too.")
    card_type: Literal["credit", "debit"] | None = None
    use_gift_card: bool = False


class CompareDeals(Args):
    product_ids: list[str] = Field(min_length=1, max_length=10, description="Product ids from search_products.")


class SearchPolicies(Args):
    query: str = Field(description="What to look up, for example 'return window for opened earphones'.")
    store: StoreName | None = None


class AskUser(Args):
    question: str = Field(description="One short question.", max_length=300)


class SubmitAnswer(Args):
    kind: Literal["deal", "no_match", "info", "out_of_scope"] = Field(description=(
        "deal: a product to buy, needs quote_id. no_match: you looked and nothing fits, or the store policies do not cover "
        "the question. info: a policy answer, needs citations. out_of_scope: not about shopping."))
    message: str = Field(description="What the shopper reads. Two to four short sentences.", max_length=1200)
    quote_id: str | None = Field(None, description="The quote for the deal you recommend, for example Q3.")
    citations: list[str] = Field(default_factory=list, description="Passage ids that support an info answer.")


@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    args: type[Args]
    run: Callable[[RunState, Args], Awaitable[dict]]
    ends_run: bool = False

    def spec(self) -> dict:
        return {"type": "function", "function": {"name": self.name, "description": self.description,
                                                 "parameters": _simple_schema(self.args.model_json_schema())}}


def _simple_schema(node):
    """Drop what some model APIs reject: titles, and 'or null' types (an optional field is just not required)."""
    if isinstance(node, list):
        return [_simple_schema(item) for item in node]
    if not isinstance(node, dict):
        return node
    if "anyOf" in node:
        real = [option for option in node["anyOf"] if option.get("type") != "null"]
        node = {**{k: v for k, v in node.items() if k != "anyOf"}, **real[0]}
    return {k: ({name: _simple_schema(prop) for name, prop in v.items()} if k == "properties" else _simple_schema(v))
            for k, v in node.items() if k not in ("title", "default")}


class Toolbox:
    """toolset "steps" gives the model small tools; "compact" gives one tool that compares stores and offers in code."""

    def __init__(self, stores: StoreClient | None = None, policies: PolicySearch | None = None,
                 toolset: Literal["steps", "compact"] = "steps", retries: int = 2, retry_wait_s: float = 0.05):
        self.stores = stores or StoreClient()
        self.policies = policies or PolicySearch()
        self.retries, self.retry_wait_s = retries, retry_wait_s
        pricing = [
            Tool("get_listings", "Price, stock and delivery days for one product at every store. Prices are before "
                 "offers.", GetListings, self._get_listings),
            Tool("get_offers", "Coupons, card offers and gift cards at one store, with their rules. The list can "
                 "include expired offers.", GetOffers, self._get_offers),
            Tool("calculate_final_price", "Work out the exact final price of one listing with the offers you choose. "
                 "Returns a quote_id, or says why an offer cannot be used. Never add up prices yourself.",
                 CalculateFinalPrice, self._calculate),
        ] if toolset == "steps" else [
            Tool("compare_deals", "For up to 10 products, find the lowest final price at each store. Checks every "
                 "coupon, gift card and card the shopper has. Returns quote_ids, cheapest first.", CompareDeals,
                 self._compare),
        ]
        tools = [
            Tool("search_products", "Find products by name, brand, category or specs. Returns product ids and the "
                 "lowest price before offers. A product a little over budget may still fit after offers.",
                 SearchProducts, self._search),
            *pricing,
            Tool("search_policies", "Search store policies on returns, refunds, delivery, warranty and offer rules.",
                 SearchPolicies, self._search_policies),
            Tool("ask_user", "Ask the shopper one question, only when you cannot choose a product without the answer. "
                 "The run pauses until they reply.", AskUser, self._ask, ends_run=True),
            Tool("submit_answer", "Give the final answer. It is checked against what the tools returned. If it is "
                 "rejected, fix the problems and submit again.", SubmitAnswer, self._submit, ends_run=True),
        ]
        self.tools = {tool.name: tool for tool in tools}

    def specs(self) -> list[dict]:
        return [tool.spec() for tool in self.tools.values()]

    async def call(self, state: RunState, name: str, raw_args: str) -> tuple[dict, str]:
        """Run one tool. Returns (result, outcome): ok, refused (bad request) or failed (our side broke)."""
        tool = self.tools.get(name)
        if tool is None:
            return {"error": f"There is no tool named {name!r}. Tools: {', '.join(self.tools)}."}, "refused"
        try:
            args = tool.args.model_validate(json.loads(raw_args or "{}"))
            return await tool.run(state, args), "ok"
        except json.JSONDecodeError:
            return {"error": "The arguments were not valid JSON. Send one JSON object."}, "refused"
        except ValidationError as error:
            problems = "; ".join(f"{'.'.join(map(str, e['loc'])) or 'arguments'}: {e['msg']}" for e in error.errors())
            return {"error": f"Bad arguments for {name}. {problems}"}, "refused"
        except (ToolProblem, OfferRejected) as error:
            return {"error": str(error)}, "refused"
        except StoreUnavailable as error:
            return {"error": f"{error}. Carry on with the other stores."}, "failed"
        except Exception:  # a bug in one tool must not lose the whole run; the log has the details
            log.exception("%s broke on %s", name, raw_args)
            return {"error": f"{name} is broken right now. Do not say it worked. Try another way."}, "failed"

    async def _reach(self, state: RunState, store: str, read: Callable[[], Awaitable]):
        """Try a store a few times. Every read is safe to repeat. If it stays down, remember that for the answer."""
        for attempt in range(self.retries + 1):
            try:
                result = await read()
                if store in state.unavailable:
                    state.unavailable.remove(store)
                return result
            except StoreUnavailable:
                if attempt == self.retries:
                    if store not in state.unavailable:
                        state.unavailable.append(store)
                    raise
                await asyncio.sleep(self.retry_wait_s * 2**attempt)

    async def _search(self, state: RunState, args: SearchProducts) -> dict:
        wanted, hint = set(words(args.query)), None
        kept, similar = self._match(wanted, args.category)
        if args.category and wanted and (not kept or kept[0][0] < len(wanted)):
            # A wrong category must not hide a product that was asked for by name. Small models guess it wrong, and then
            # give up. It has to be the name: "512GB" also matches laptops, and that is no answer to "a 512GB phone".
            anywhere, others = self._match(wanted, None)
            if anywhere and wanted & {word for word in words(anywhere[0][1].name) if word.isalpha() and len(word) > 2}:
                kept, similar = anywhere, others
                hint = f"Nothing in {args.category!r} matches fully, so every category is shown."
        if not kept:
            return {"products": [], "hint": "Nothing matched. Try fewer words, or an empty query with a category."}
        found = []
        for _, product in kept[:12]:
            state.products_seen[product.id] = product.specs
            prices = [l.price for l in LISTINGS.values() if l.product_id == product.id and l.in_stock]
            found.append({"product_id": product.id, "name": product.name, "category": product.category, **product.specs,
                          "lowest_listed_price": min(prices, default="out of stock everywhere")})
        result = {"products": found, "more_not_shown": max(len(kept) - 12, 0)}
        if similar:
            result["similar_but_missing_a_word"] = [f"{product.name} ({product.id})" for _, product in similar[:6]]
        return {**result, "hint": hint} if hint else result

    @staticmethod
    def _match(wanted: set[str], category: str | None) -> tuple[list, list]:
        """Products ranked by how many of the words they contain, and near misses kept apart.

        If some product has every word, only those are the result. Showing "Nova 5" next to an exact "Nova 5 Pro" once
        led the agent to recommend the cheaper phone, which is not the one that was asked for."""
        scored = []
        for product in PRODUCTS.values():
            if category is None or product.category == category:
                specs = " ".join(f"{key} {value}" for key, value in product.specs.items() if value != "no")
                scored.append((len(wanted & set(words(f"{product.name} {product.category} {specs}"))), product))
        scored.sort(key=lambda pair: -pair[0])
        best = scored[0][0] if scored else 0
        enough = best if best == len(wanted) else max(best / 2, 1)
        kept = [pair for pair in scored if pair[0] >= enough]
        similar = [pair for pair in scored if max(best / 2, 1) <= pair[0] < enough]
        return kept, similar

    async def _listings_for(self, state: RunState, product_id: str) -> tuple[list, list[str]]:
        if product_id not in PRODUCTS:
            raise ToolProblem(f"There is no product {product_id}. Use an id from search_products.")
        names = [store.name for store in STORES if PRODUCTS[product_id].category in store.categories]
        answers = await asyncio.gather(
            *(self._reach(state, name, lambda name=name: self.stores.listing(name, product_id)) for name in names),
            return_exceptions=True)
        down = [name for name, answer in zip(names, answers) if isinstance(answer, StoreUnavailable)]
        if unexpected := [a for a in answers if isinstance(a, Exception) and not isinstance(a, StoreUnavailable)]:
            raise unexpected[0]
        return [a for a in answers if a is not None and not isinstance(a, Exception)], down

    async def _get_listings(self, state: RunState, args: GetListings) -> dict:
        listings, down = await self._listings_for(state, args.product_id)
        state.listings_seen += [l.id for l in listings if l.id not in state.listings_seen]
        return {"product": PRODUCTS[args.product_id].name,
                "listings": [{"listing_id": l.id, "store": l.store, "listed_price": l.price, "in_stock": l.in_stock,
                              "delivery_days": l.delivery_days, "seller_note": l.seller_note} for l in listings],
                "stores_that_did_not_answer": down}

    async def _get_offers(self, state: RunState, args: GetOffers) -> dict:
        coupons, cards, gifts = await self._reach(state, args.store, lambda: self.stores.offers(args.store))
        return {"store": args.store,
                "coupons": [{"code": c.code, "discount": f"{c.value:g}%" if c.kind == "percent" else int(c.value),
                             "max_discount": c.max_discount, "min_spend": c.min_spend, "expires": c.expires.isoformat(),
                             "categories": list(c.categories) or "all", "new_users_only": c.new_users_only,
                             "works_with_card_offer": c.works_with_card_offer} for c in coupons],
                "card_offers": [{"bank": o.bank, "card_type": o.card_type, "discount": f"{o.percent:g}%",
                                 "max_discount": o.max_discount, "min_spend_after_coupon": o.min_spend,
                                 "expires": o.expires.isoformat()} for o in cards],
                "gift_cards": [{"discount": f"{g.percent:g}%", "max_value": g.max_value,
                                "works_with_card_offer": False} for g in gifts]}

    def _keep(self, state: RunState, q: Quote) -> dict:
        known = next((key for key, value in state.quotes.items() if value == q.as_dict()), None)
        quote_id = known or f"Q{len(state.quotes) + 1}"
        state.quotes[quote_id] = q.as_dict()
        return {"quote_id": quote_id, **q.as_dict()}

    async def _calculate(self, state: RunState, args: CalculateFinalPrice) -> dict:
        if args.listing_id not in state.listings_seen:
            raise ToolProblem(f"{args.listing_id} has not come from get_listings in this run. Call get_listings first.")
        if bool(args.card_bank) != bool(args.card_type):
            raise ToolProblem("Send card_bank and card_type together, or neither.")
        listing = LISTINGS[args.listing_id]
        price = await self._reach(state, listing.store, lambda: self.stores.checkout_price(listing))
        card = Card(args.card_bank, args.card_type) if args.card_bank else None
        result = self._keep(state, quote(listing, state.shopper, coupon_code=args.coupon_code or None, card=card,
                                         gift_card=args.use_gift_card, price=price))
        if price != listing.price:
            result["price_changed"] = f"The price moved from {listing.price} to {price} since the listing was read."
        return result

    async def _compare(self, state: RunState, args: CompareDeals) -> dict:
        async def price_one(listing: Listing) -> Quote | str | None:
            try:
                price = await self._reach(state, listing.store, lambda: self.stores.checkout_price(listing))
            except StoreUnavailable:
                return None  # _reach has already noted that this store is down
            return best_quote(listing, state.shopper, price=price) or listing.id

        found = await asyncio.gather(*(self._listings_for(state, p) for p in dict.fromkeys(args.product_ids)))
        listings = [listing for group, _ in found for listing in group]
        state.listings_seen += [l.id for l in listings if l.id not in state.listings_seen]
        priced = await asyncio.gather(*map(price_one, listings))
        down = {name for _, names in found for name in names} | {
            l.store for l, result in zip(listings, priced) if result is None}
        deals = sorted((q for q in priced if isinstance(q, Quote)), key=lambda q: q.final_price)
        sold_out = [q for q in priced if isinstance(q, str)]
        # Only what the model needs to choose. The full quote stays in the run, under its quote_id.
        shown = ("quote_id", "product", "store", "listed_price", "lines", "final_price", "delivery_days")
        return {"deals": [{k: v for k, v in self._keep(state, q).items() if k in shown} for q in deals],
                "out_of_stock": sold_out,
                "stores_that_did_not_answer": sorted(down)}

    async def _search_policies(self, state: RunState, args: SearchPolicies) -> dict:
        found = await self.policies.search(args.query, args.store)
        state.passages.update({p.id: p.text for p in found})
        if not found:
            return {"passages": [], "hint": "No policy matches. If another wording also fails, say it is not covered."}
        return {"passages": [{"id": p.id, "store": p.store, "title": p.title, "text": p.text} for p in found]}

    async def _ask(self, state: RunState, args: AskUser) -> dict:
        state.status = "needs_input"
        state.answer = {"kind": "question", "message": args.question}
        return {"status": "waiting for the shopper"}

    async def _submit(self, state: RunState, args: SubmitAnswer) -> dict:
        # Models sometimes add the title or text after the id. The id is what matters.
        args.citations = [next((i for i in state.passages if c.strip("[]() ").startswith(i)), c) for c in args.citations]
        choice, wording = check_choice(state, args), check_wording(state, args)
        if args.kind == "deal" and not choice:
            state.chosen_quote = args.quote_id
        message, by_code = args.message, False
        if wording and not choice and args.kind == "deal" and state.rejected_answers:
            # The choice is proven and only the sentence is wrong, for the second time. So code writes the sentence.
            message, by_code, wording = plain_message(state.quotes[args.quote_id]), True, []
        if choice or wording:
            state.rejected_answers += 1
            return {"accepted": False, "problems": choice + wording}
        state.status = "done"
        state.answer = build_answer(state, args.kind, message, args.quote_id, args.citations)
        if by_code:
            state.answer["written_by_code"] = True
        return {"accepted": True}


_MONEY = re.compile(r"(?:₹|\brs\.?|\binr)\s*([\d,]+)", re.IGNORECASE)
_LOOSE_NUMBER = re.compile(r"(?<![\w-])(\d[\d,]*(?:\.\d+)?)\s*(k\b|thousand\b|lakhs?\b)?(?![\w-])", re.IGNORECASE)
_SCALE = {"k": 1_000, "thousand": 1_000, "lakh": 100_000, "lakhs": 100_000}
_MONEY_FIELDS = {"listed_price", "lowest_listed_price", "final_price", "total_saving", "amount", "discount",
                 "max_discount", "min_spend", "min_spend_after_coupon", "max_value"}
_TEXT_FIELDS = {"text", "error", "price_changed"}


def money_in(text: str) -> set[int]:
    return {int(found.replace(",", "")) for found in _MONEY.findall(text) if found.strip(",")}


def numbers_in_text(text: str) -> set[int]:
    """Plain numbers in a sentence, including "70k" and "1.5 lakh". Ids and dates are skipped."""
    return {int(float(n.replace(",", "")) * _SCALE.get(unit.lower(), 1)) for n, unit in _LOOSE_NUMBER.findall(text)}


def amounts_in(result) -> set[int]:
    """The money in a tool result. Only money fields count: "delivery in 1 day" must not make a price of ₹1 look real.
    Seller notes are left out on purpose, because a seller can write any price there."""
    if isinstance(result, list):
        return set().union(*map(amounts_in, result))
    if not isinstance(result, dict):
        return set()
    found: set[int] = set()
    for key, value in result.items():
        if key in _MONEY_FIELDS and isinstance(value, int):
            found.add(abs(value))
        elif key in _TEXT_FIELDS and isinstance(value, str):
            found |= numbers_in_text(value)
        else:
            found |= amounts_in(value)
    return found


def size_not_given(state: RunState, q: dict) -> bool:
    """True for a shoe in a size the shopper never mentioned. A shoe that does not fit is not a deal."""
    size = PRODUCTS[q["product_id"]].specs.get("size_uk")
    return size is not None and size not in numbers_in_text(state.request)


def check_choice(state: RunState, answer: SubmitAnswer) -> list[str]:
    """Is what it recommends or cites real? The model's word is never enough."""
    problems = []
    if answer.kind == "deal":
        chosen = state.quotes.get(answer.quote_id or "")
        if chosen is None:
            cheapest_first = sorted(state.quotes, key=lambda key: state.quotes[key]["final_price"])[:6]
            valid = ", ".join(f"{key} ({state.quotes[key]['product']} at {state.quotes[key]['store']})" for key in cheapest_first)
            problems.append("Set the field quote_id to the quote you recommend. " + (
                f"Quotes in this run: {valid}." if valid else "There are no quotes yet, so use a price tool first."))
        else:
            cheaper = [key for key, q in state.quotes.items() if q["listing_id"] == chosen["listing_id"]
                       and q["final_price"] < chosen["final_price"]]
            if size_not_given(state, chosen):
                problems.append("The shopper has not said this shoe size. Use ask_user to ask for their UK size. Do not guess.")
            if cheaper:
                problems.append(f"{cheaper[0]} is the same listing at a lower final price. Use the lower quote.")
    if answer.kind == "info":
        if not answer.citations:
            problems.append("An info answer needs citations from search_policies.")
        if missing := [c for c in answer.citations if c not in state.passages]:
            problems.append(f"These citations were never returned by search_policies: {', '.join(missing)}.")
    if answer.kind == "no_match" and not any(name.startswith("search_") for name in state.calls_made):
        problems.append("Look first. Use search_products or search_policies before saying nothing fits.")
    return problems


def check_wording(state: RunState, answer: SubmitAnswer) -> list[str]:
    """Is every amount in the message one that a tool returned, or that the shopper wrote?"""
    unknown = money_in(answer.message) - set(state.amounts_seen) - numbers_in_text(state.request)
    if not unknown:
        return []
    chosen = state.quotes.get(answer.quote_id or "")
    right = f" The final price of {answer.quote_id} is {chosen['final_price']}." if chosen else ""
    amounts = ", ".join(map(str, sorted(unknown)))
    return [f"These amounts are not in any tool result: {amounts}. Use only amounts the tools returned.{right}"]


def plain_message(q: dict) -> str:
    offers = [f"coupon {q['coupon_code']}"] if q.get("coupon_code") else []
    if payment := q.get("payment"):
        offers.append(f"a discounted {payment}" if "gift card" in payment else f"your {payment}")
    using = f", using {' and '.join(offers)}" if offers else ""
    days = "1 day" if q["delivery_days"] == 1 else f"{q['delivery_days']} days"
    return f"{q['product']} costs ₹{q['final_price']:,} at {q['store']}{using}. It arrives in {days}."


def build_answer(state: RunState, kind: str, message: str, quote_id: str | None, citations: list[str]) -> dict:
    """Facts the shopper must see are added here by code, so they do not depend on the model remembering them."""
    answer = {"kind": kind, "message": message, "notes": []}
    if kind == "deal" and quote_id:
        answer["deal"] = {"quote_id": quote_id, **state.quotes[quote_id]}
    if citations:
        answer["citations"] = citations
    if state.unavailable and kind in ("deal", "no_match"):
        answer["notes"].append(f"Could not check {', '.join(sorted(state.unavailable))}. A better price may exist there.")
    return answer
