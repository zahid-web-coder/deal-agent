"""The only place a final price is worked out. The model never does this maths.

Rules, in order: coupon on the listed price, then either a card offer or a gift card on what is left, then delivery.
Money is whole rupees and every discount is rounded down, so the price shown is never lower than the real one.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import date
from itertools import product as pairs

from .catalog import CARD_OFFERS, COUPONS, GIFT_CARDS, LISTINGS, PRODUCTS, STORES, TODAY, Faults, Listing

_STORES = {store.name: store for store in STORES}


@dataclass(frozen=True)
class Card:
    bank: str
    card_type: str


@dataclass(frozen=True)
class Shopper:
    cards: tuple[Card, ...] = ()
    new_to: tuple[str, ...] = ()  # stores where this person has never ordered


class OfferRejected(Exception):
    """An offer cannot be used. The message says why, so the agent can try something else."""


@dataclass(frozen=True)
class Quote:
    listing_id: str
    product_id: str
    product: str
    store: str
    listed_price: int
    lines: list[dict] = field(default_factory=list)
    final_price: int = 0
    total_saving: int = 0
    delivery_days: int = 0
    coupon_code: str | None = None
    payment: str | None = None

    def as_dict(self) -> dict:
        return {key: value for key, value in asdict(self).items() if value is not None}


def quote(listing: Listing, shopper: Shopper, *, coupon_code: str | None = None, card: Card | None = None,
          gift_card: bool = False, price: int | None = None, today: date = TODAY) -> Quote:
    """Price one listing with one choice of offers, or raise OfferRejected with the reason."""
    if not listing.in_stock:
        raise OfferRejected(f"{listing.id} is out of stock at {listing.store}.")
    if card and gift_card:
        raise OfferRejected("A card offer and a gift card cannot be used on the same order. Choose one.")
    listed = listing.price if price is None else price
    category, store = PRODUCTS[listing.product_id].category, _STORES[listing.store]
    lines, payable, payment = [], listed, None

    if coupon_code:
        coupon = next((c for c in COUPONS if c.code == coupon_code.upper() and c.store == listing.store), None)
        if coupon is None:
            raise OfferRejected(f"{listing.store} has no coupon {coupon_code}.")
        if coupon.expires < today:
            raise OfferRejected(f"{coupon.code} expired on {coupon.expires.isoformat()}.")
        if coupon.categories and category not in coupon.categories:
            raise OfferRejected(f"{coupon.code} is only for: {', '.join(coupon.categories)}.")
        if listed < coupon.min_spend:
            raise OfferRejected(f"{coupon.code} needs a spend of at least {coupon.min_spend}; this is {listed}.")
        if coupon.new_users_only and listing.store not in shopper.new_to:
            raise OfferRejected(f"{coupon.code} is only for people new to {listing.store}.")
        if card and not coupon.works_with_card_offer:
            raise OfferRejected(f"{coupon.code} cannot be combined with a card offer. Choose one.")
        off = int(listed * coupon.value / 100) if coupon.kind == "percent" else int(coupon.value)
        off = min(off, coupon.max_discount)
        payable -= off
        lines.append({"label": f"Coupon {coupon.code}", "amount": -off})

    if card:
        if card not in shopper.cards:
            raise OfferRejected(f"The shopper has no {card.bank} {card.card_type} card.")
        offer = next((o for o in CARD_OFFERS if o.store == listing.store and o.bank == card.bank
                      and o.card_type == card.card_type), None)
        if offer is None:
            raise OfferRejected(f"{listing.store} has no offer for {card.bank} {card.card_type} cards.")
        if offer.expires < today:
            raise OfferRejected(f"That card offer expired on {offer.expires.isoformat()}.")
        if payable < offer.min_spend:
            raise OfferRejected(f"That card offer needs {offer.min_spend} after the coupon; this is {payable}.")
        off = min(int(payable * offer.percent / 100), offer.max_discount)
        payable -= off
        payment = f"{card.bank} {card.card_type} card"
        lines.append({"label": f"{payment} offer", "amount": -off})

    if gift_card:
        gift = next((g for g in GIFT_CARDS if g.store == listing.store), None)
        if gift is None:
            raise OfferRejected(f"{listing.store} sells no discounted gift cards.")
        off = int(min(payable, gift.max_value) * gift.percent / 100)
        payable -= off
        payment = f"{listing.store} gift card"
        lines.append({"label": f"Discounted {payment}", "amount": -off})

    saving = listed - payable
    delivery = 0 if listed >= store.free_delivery_from else store.delivery_fee
    if delivery:
        lines.append({"label": "Delivery", "amount": delivery})
    return Quote(listing.id, listing.product_id, PRODUCTS[listing.product_id].name, listing.store, listed, lines,
                 payable + delivery, saving, listing.delivery_days, coupon_code.upper() if coupon_code else None, payment)


def best_quote(listing: Listing, shopper: Shopper, *, price: int | None = None) -> Quote | None:
    """Try every allowed mix of offers on one listing. None when it is out of stock."""
    coupons = [None] + [c.code for c in COUPONS if c.store == listing.store]
    payments = [{}] + [{"card": card} for card in shopper.cards] + [{"gift_card": True}]
    quotes = []
    for code, payment in pairs(coupons, payments):
        try:
            quotes.append(quote(listing, shopper, coupon_code=code, price=price, **payment))
        except OfferRejected:
            continue
    return min(quotes, key=lambda q: (q.final_price, len(q.lines)), default=None)


@dataclass(frozen=True)
class Want:
    """What the shopper needs, written as data. Evals use it to know the right answer without asking any model."""

    product_ids: tuple[str, ...] = ()
    category: str | None = None
    at_least: dict[str, int] = field(default_factory=dict)
    equals: dict[str, str | int] = field(default_factory=dict)
    max_price: int | None = None
    max_delivery_days: int | None = None

    def fits_product(self, product_id: str) -> bool:
        product = PRODUCTS[product_id]
        return ((not self.product_ids or product_id in self.product_ids)
                and (self.category is None or product.category == self.category)
                and all(isinstance(product.specs.get(k), int) and product.specs[k] >= v for k, v in self.at_least.items())
                and all(str(product.specs.get(k, "")).startswith(str(v)) for k, v in self.equals.items()))

    def fits_quote(self, q: Quote) -> bool:
        return (self.fits_product(q.product_id) and (self.max_price is None or q.final_price <= self.max_price)
                and (self.max_delivery_days is None or q.delivery_days <= self.max_delivery_days))


def cheapest(want: Want, shopper: Shopper, faults: Faults | None = None) -> Quote | None:
    """The right answer, found by checking everything. This is the answer key for the evals."""
    faults = faults or Faults()
    quotes = [best_quote(l, shopper, price=faults.live_price.get(l.id)) for l in LISTINGS.values()
              if l.store not in faults.down and want.fits_product(l.product_id)]
    return min((q for q in quotes if q and want.fits_quote(q)), key=lambda q: q.final_price, default=None)
