import pytest

from deal_agent.catalog import LISTINGS, Faults
from deal_agent.pricing import Card, OfferRejected, Shopper, Want, best_quote, cheapest, quote

KAVERI = Card("Kaveri Bank", "credit")
SHOPPER = Shopper((KAVERI,))


def test_coupon_then_card_then_delivery_by_hand():
    # 18939: NOVA10 is 10% capped at 1500 -> 17439; Kaveri is 10% capped at 1750 (10% is 1743) -> 15696.
    q = quote(LISTINGS["P05-NO"], SHOPPER, coupon_code="nova10", card=KAVERI)
    assert [line["amount"] for line in q.lines] == [-1500, -1743]
    assert (q.final_price, q.total_saving, q.coupon_code) == (15696, 3243, "NOVA10")


def test_gift_card_only_discounts_up_to_its_limit():
    q = quote(LISTINGS["P02-NO"], SHOPPER, gift_card=True)
    assert q.final_price == 32489 - 400  # 4% of 10000, not 4% of the whole price


def test_delivery_is_added_below_the_free_limit():
    q = quote(LISTINGS["P15-DA"], Shopper())
    assert q.final_price == q.listed_price + 99


@pytest.mark.parametrize("listing, offers, reason", [
    ("P02-NO", {"coupon_code": "FESTIVE20"}, "expired"),
    ("P02-NO", {"coupon_code": "FREE5000"}, "no coupon"),
    ("P02-NO", {"coupon_code": "NEWNOVA"}, "people new to"),
    ("P02-NO", {"coupon_code": "MEGA1500"}, "no coupon"),
    ("P18-NO", {"coupon_code": "NOVA10"}, "at least 5000"),
    ("P30-ME", {"coupon_code": "STEP300"}, "only for: shoes"),
    ("P02-ME", {"coupon_code": "MEGA1500", "card": KAVERI}, "cannot be combined with a card"),
    ("P02-NO", {"card": KAVERI, "gift_card": True}, "Choose one"),
    ("P02-NO", {"card": Card("Nilgiri Bank", "debit")}, "has no Nilgiri"),
    ("P02-TE", {"card": KAVERI}, "expired"),
    ("P01-NO", {}, "out of stock"),
])
def test_offers_that_must_be_refused(listing, offers, reason):
    with pytest.raises(OfferRejected, match=reason):
        quote(LISTINGS[listing], SHOPPER, **offers)


def test_new_shopper_coupon_works_only_for_new_shoppers():
    assert quote(LISTINGS["P02-NO"], Shopper(new_to=("NovaKart",)), coupon_code="NEWNOVA").total_saving == 500


def test_answer_key_ignores_stores_that_are_down_and_uses_the_live_price():
    want = Want(("P02",))
    assert cheapest(want, SHOPPER).store == "NovaKart"
    assert cheapest(want, SHOPPER, Faults(down={"NovaKart"})).store != "NovaKart"
    assert cheapest(want, SHOPPER, Faults(live_price={"P02-NO": 39999})).store != "NovaKart"


def test_answer_key_respects_every_need():
    want = Want(category="laptop", at_least={"ram_gb": 16}, equals={"gpu": "dedicated"}, max_price=70000)
    q = cheapest(want, Shopper())
    assert (q.product, q.final_price) == ("Terra Book 15 16GB/512GB", 63349)
    assert cheapest(Want(("P22",)), Shopper()) is None  # out of stock everywhere


def test_best_quote_is_never_worse_than_paying_the_listed_price():
    for listing in LISTINGS.values():
        best = best_quote(listing, SHOPPER)
        assert (best is None) == (not listing.in_stock)
        if best:
            assert best.final_price <= quote(listing, SHOPPER).final_price
