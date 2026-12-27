import asyncio
import json

import pytest
from helpers import Script, results

from deal_agent.catalog import Faults, StoreClient
from deal_agent.harness import Agent, Limits
from deal_agent.models import ModelBusy, ModelError, Usage
from deal_agent.pricing import Card, Shopper
from deal_agent.tools import Toolbox, amounts_in, money_in, numbers_in_text
from deal_agent.tracing import TraceStore

SHOPPER = Shopper((Card("Kaveri Bank", "credit"),))
FIND = [("search_products", {"query": "Orbit Nova 5 256GB"})]
LIST = [("get_listings", {"product_id": "P02"})]
PRICE = [("calculate_final_price", {"listing_id": "P02-NO", "coupon_code": "NOVA10", "card_bank": "Kaveri Bank",
                                    "card_type": "credit"})]


def answer(message="Buy it at NovaKart for ₹29,239.", kind="deal", **more):
    return [("submit_answer", {"kind": kind, "message": message, **({"quote_id": "Q1"} if kind == "deal" else {}), **more})]


def run(model, *, faults=None, limits=None, traces=None, request="Cheapest Orbit Nova 5 256GB?", **toolbox):
    agent = Agent(model, Toolbox(StoreClient(faults), retry_wait_s=0, **toolbox), traces=traces, limits=limits)
    return asyncio.run(agent.run(request, SHOPPER))


def test_normal_run_gives_a_checked_deal():
    state = run(Script(FIND, LIST, PRICE, answer()))
    assert state.status == "done"
    assert state.answer["deal"]["final_price"] == 29239
    assert state.answer["notes"] == []


def test_an_invented_price_is_sent_back_and_never_reaches_the_shopper():
    state = run(Script(FIND, LIST, PRICE, answer("It is only ₹19,999!"), answer()))
    assert "19999" in results(state)[3]["problems"][0]
    assert state.status == "done" and "19,999" not in state.answer["message"]


def test_when_only_the_words_are_wrong_twice_code_writes_them():
    state = run(Script(FIND, LIST, PRICE, answer("Only ₹2,923!")))
    assert "The final price of Q1 is 29239" in results(state)[3]["problems"][0]
    assert state.status == "done" and state.answer["written_by_code"] is True
    assert state.answer["message"] == ("Orbit Nova 5 256GB costs ₹29,239 at NovaKart, using coupon NOVA10 and your Kaveri "
                                       "Bank credit card. It arrives in 2 days.")


def test_a_deal_needs_a_real_quote():
    state = run(Script(FIND, answer(quote_id="Q9"), LIST, PRICE, answer()))
    assert results(state)[1]["accepted"] is False
    assert state.status == "done"


def test_a_worse_quote_for_the_same_listing_is_rejected():
    plain = [("calculate_final_price", {"listing_id": "P02-NO"})]
    state = run(Script(FIND, LIST, plain, PRICE, answer("Buy it at NovaKart.", quote_id="Q1"),
                       answer("Buy it at NovaKart.", quote_id="Q2")))
    assert "lower final price" in results(state)[4]["problems"][0]
    assert state.answer["deal"]["quote_id"] == "Q2"


def test_failed_tool_can_never_be_reported_as_success():
    expired = [("calculate_final_price", {"listing_id": "P02-NO", "coupon_code": "FESTIVE20"})]
    state = run(Script(FIND, LIST, expired, answer("Coupon FESTIVE20 worked, pay ₹28,489.")))
    assert state.status == "stopped" and state.stop_reason == "answer rejected too often"
    assert state.answer["kind"] == "failed"


def test_store_that_is_down_is_named_by_code_even_if_the_model_forgets():
    price = [("calculate_final_price", {"listing_id": "P02-ME"})]
    state = run(Script(FIND, LIST, price, answer("Buy it at MegaBasket.")), faults=Faults(down={"NovaKart"}))
    assert "NovaKart" in state.answer["notes"][0]


def test_store_that_fails_once_is_retried_without_bothering_the_model():
    state = run(Script(FIND, LIST, PRICE, answer()), faults=Faults(fail_first={"NovaKart": 2}))
    assert results(state)[1]["stores_that_did_not_answer"] == []
    assert state.answer["notes"] == []


def test_checkout_price_wins_over_the_price_seen_earlier():
    state = run(Script(FIND, LIST, PRICE, answer("Buy it at NovaKart.")), faults=Faults(live_price={"P02-NO": 34999}))
    assert "moved" in results(state)[2]["price_changed"]
    assert state.answer["deal"]["listed_price"] == 34999


def test_repeating_one_call_stops_the_run_with_the_best_proven_price():
    state = run(Script(FIND, LIST, PRICE, FIND))
    assert state.stop_reason == "stuck repeating one call"
    assert state.answer["deal"]["final_price"] == 29239 and state.answer["complete"] is False


@pytest.mark.parametrize("limits, reason", [
    (Limits(steps=3, same_call=99), "step limit"),
    (Limits(tool_calls=3, same_call=99), "tool call limit"),
    (Limits(cost_usd=0.00025, same_call=99), "cost limit"),
])
def test_limits(limits, reason):
    state = run(Script(FIND), limits=limits)
    assert (state.status, state.stop_reason) == ("stopped", reason)


def test_time_limit_interrupts_a_slow_model():
    async def slow(_messages):
        await asyncio.sleep(5)
    state = run(Script(slow), limits=Limits(seconds=0.05))
    assert state.stop_reason == "time limit" and state.active_s < 1


def test_plain_text_is_not_an_answer():
    state = run(Script("The cheapest is ₹1!"))
    assert state.stop_reason == "no answer submitted" and state.answer["kind"] == "failed"


def test_bad_calls_get_a_useful_message_and_the_run_goes_on():
    state = run(Script([("buy_now", {})], [("get_listings", "{oops")], [("get_listings", {"id": "P02"})],
                       [("get_listings", {"product_id": "P99"})], FIND, LIST, PRICE, answer()))
    errors = [r["error"] for r in results(state)[:4]]
    assert "no tool named" in errors[0] and "valid JSON" in errors[1]
    assert "product_id" in errors[2] and "search_products" in errors[3]
    assert state.status == "done"


def test_lookups_in_one_step_run_together_and_keep_their_order():
    both = [("get_offers", {"store": "NovaKart"}), ("get_offers", {"store": "TechTown"}), LIST[0]]
    state = asyncio.run(Agent(Script(FIND, both, PRICE, answer()), Toolbox(StoreClient(delay_s=0.1))).run("x", SHOPPER))
    assert [r.get("store", r.get("product")) for r in results(state)[1:4]] == ["NovaKart", "TechTown", "Orbit Nova 5 256GB"]
    assert state.active_s < 0.35  # one wait for the three look-ups and one for the price, not four


def test_question_pauses_the_run_and_the_reply_carries_on():
    traces = TraceStore()
    model = Script([("ask_user", {"question": "Which size?"})], FIND, LIST, PRICE, answer())
    agent = Agent(model, Toolbox(), traces=traces)
    state = asyncio.run(agent.run("Find me the phone", SHOPPER))
    assert (state.status, state.answer["message"]) == ("needs_input", "Which size?")
    state = asyncio.run(agent.reply(state.run_id, "256GB"))
    assert state.status == "done" and state.answer["deal"]["final_price"] == 29239
    with pytest.raises(ValueError):
        asyncio.run(agent.reply(state.run_id, "again"))


def test_asking_the_same_question_twice_pauses_both_times():
    agent = Agent(Script([("ask_user", {"question": "Which size?"})]), Toolbox())
    state = asyncio.run(agent.run("Find me shoes", SHOPPER))
    again = asyncio.run(agent.reply(state.run_id, "Not sure"))
    assert (again.status, again.step) == ("needs_input", 2)


def test_a_crashed_run_resumes_from_the_last_finished_step(tmp_path):
    path = tmp_path / "traces.db"
    crash = KeyboardInterrupt("power cut")

    def die(_messages):
        raise crash
    with pytest.raises(KeyboardInterrupt):
        run(Script(FIND, LIST, die), traces=TraceStore(path))
    traces = TraceStore(path)  # a new process would open the file again like this
    [row] = traces.query("SELECT run_id, status FROM runs")
    assert row["status"] == "running"
    model = Script(PRICE, answer())
    state = asyncio.run(Agent(model, Toolbox(), traces=traces).resume(row["run_id"]))
    assert state.status == "done" and state.answer["deal"]["final_price"] == 29239
    assert len(model.seen) == 2  # the first two steps were not paid for again


def test_a_shopper_who_leaves_ends_the_run():
    async def slow(_messages):
        await asyncio.sleep(5)

    async def go():
        traces = TraceStore()
        task = asyncio.create_task(Agent(Script(FIND, slow), Toolbox(), traces=traces).run("x", SHOPPER))
        await asyncio.sleep(0.05)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        return traces.query("SELECT status, stop_reason FROM runs")
    assert asyncio.run(go()) == [{"status": "stopped", "stop_reason": "shopper left"}]


@pytest.mark.parametrize("error", [ModelBusy("HTTP 503"), ModelError("HTTP 400")])
def test_model_failure_ends_cleanly(error):
    state = run(Script(FIND, LIST, PRICE, error))
    assert state.stop_reason.startswith("model problem")
    assert state.answer["deal"]["final_price"] == 29239  # the proven price is still given


def test_every_call_is_traced_and_the_totals_add_up():
    traces = TraceStore()
    state = run(Script(FIND, LIST, PRICE, answer("₹1"), answer()), traces=traces)
    spans = traces.query("SELECT * FROM spans WHERE run_id = ? ORDER BY id", (state.run_id,))
    assert [s["name"] for s in spans if s["kind"] == "tool"] == [
        "search_products", "get_listings", "calculate_final_price", "submit_answer", "submit_answer"]
    assert [s["outcome"] for s in spans if s["name"] == "submit_answer"] == ["rejected", "ok"]
    assert sum(s["cost_usd"] or 0 for s in spans) == pytest.approx(state.cost_usd) == pytest.approx(0.0005)


def test_unknown_cost_is_not_reported_as_free():
    state = run(Script(FIND, LIST, PRICE, answer(), usage=Usage(10, 5, 0, None)))
    assert state.cost_known is False


def test_a_shoe_size_is_never_guessed():
    steps = [[("search_products", {"query": "Strider Run 3"})], [("compare_deals", {"product_ids": ["P20", "P21"]})],
             answer("Buy it at MegaBasket."), [("ask_user", {"question": "Which UK size?"})]]
    state = run(Script(*steps), toolset="compact", request="Cheapest Strider Run 3")
    assert "UK size" in results(state)[2]["problems"][0]
    assert state.status == "needs_input"
    given = run(Script(*steps), toolset="compact", request="Cheapest Strider Run 3 in UK 8")
    assert given.status == "done" and given.answer["deal"]["product_id"] == "P20"


def test_an_unfinished_run_does_not_suggest_a_guessed_size():
    looks = [[("search_products", {"query": "Strider Run 3"})], [("compare_deals", {"product_ids": ["P20"]})], ModelError("400")]
    assert run(Script(*looks), toolset="compact", request="Cheapest Strider Run 3").answer["kind"] == "failed"
    assert run(Script(*looks), toolset="compact", request="Strider Run 3 size 8").answer["deal"]["product_id"] == "P20"


def test_a_bug_in_a_tool_does_not_lose_the_run(monkeypatch):
    def broken(*_args, **_more):
        raise ZeroDivisionError("bug")
    monkeypatch.setattr("deal_agent.tools.best_quote", broken)
    state = run(Script(FIND, [("compare_deals", {"product_ids": ["P02"]})], answer("It costs ₹29,239.")), toolset="compact")
    assert "broken right now" in results(state)[1]["error"] and "bug" not in results(state)[1]["error"]
    assert state.answer["kind"] == "failed"  # and it still cannot claim a price


def test_a_flood_of_tool_calls_in_one_step_is_cut():
    flood = [("search_policies", {"query": f"refund {n}"}) for n in range(100)]
    state = run(Script(flood), limits=Limits(tool_calls=10))
    assert (state.tool_calls, state.stop_reason) == (10, "tool call limit")
    assert len(results(state)) == 100 and sum("Skipped" in r.get("error", "") for r in results(state)) == 90


def test_a_citation_with_extra_text_still_counts():
    look = [("search_policies", {"query": "shoes size exchange", "store": "DailyDen"})]
    state = run(Script(look, answer("The first exchange is free.", "info", citations=["dailyden/shoes - Shoes can be tried"])))
    assert state.answer["citations"] == ["dailyden/shoes"]


def test_policy_answer_needs_a_passage_that_was_really_found():
    look = [("search_policies", {"query": "return opened earbuds", "store": "TechTown"})]
    good = "techtown/opened-earphones-and-earbuds"
    state = run(Script(look, answer("Yes, within 7 days.", "info", citations=["techtown/made-up"]),
                       answer("Yes, within 7 days.", "info", citations=[good])))
    assert "never returned" in results(state)[1]["problems"][0]
    assert state.answer["citations"] == [good]


def test_compact_tools_reach_the_same_price_in_fewer_steps():
    state = run(Script(FIND, [("compare_deals", {"product_ids": ["P02"]})], answer()), toolset="compact")
    assert state.answer["deal"]["final_price"] == 29239 and state.step == 3


@pytest.mark.parametrize("args, first, hinted", [
    ({"query": "Orbit Nova 5 256GB"}, "P02", False),
    ({"query": "Orbit Nova 5 256GB", "category": "laptop"}, "P02", True),  # a wrong guess must not hide the product
    ({"query": "16GB", "category": "laptop"}, "P11", False),
    ({"category": "shoes"}, "P20", False),
    ({"query": "512GB", "category": "phone"}, "P01", False),  # and laptops are no answer to "a 512GB phone"
    ({"query": "8GB RAM", "category": "phone"}, "P01", False),  # a right category must be kept
    ({"query": "noise cancelling earbuds", "category": "audio"}, "P16", False),  # not the pair that says "no"
    ({"query": "zzz"}, None, True),
])
def test_product_search(args, first, hinted):
    state = run(Script([("search_products", args)], [("ask_user", {"question": "?"})]))
    found = results(state)[0]
    assert (found["products"][0]["product_id"] if found["products"] else None) == first
    assert ("hint" in found) is hinted


def test_an_exact_match_is_not_mixed_with_similar_products():
    def look(query):
        state = run(Script([("search_products", {"query": query})], [("ask_user", {"question": "?"})]))
        return results(state)[0]

    def ids(query):
        return [p["product_id"] for p in look(query)["products"]]
    assert ids("Orbit Nova 5 Pro") == ["P03"]
    assert "Orbit Nova 5 256GB (P02)" in look("Orbit Nova 5 Pro")["similar_but_missing_a_word"]
    assert ids("Orbit Nova 5") == ["P01", "P02", "P03"]
    assert set(ids("cheap running shoes")) >= {"P20", "P25"}  # no product has the word "cheap", so close ones are shown


def test_compact_tool_asks_every_store_at_once():
    slow = Toolbox(StoreClient(delay_s=0.05), toolset="compact")
    model = Script(FIND, [("compare_deals", {"product_ids": ["P02", "P03", "P05", "P06"]})], answer("Buy it at NovaKart."))
    state = asyncio.run(Agent(model, slow).run("x", SHOPPER))
    assert len(results(state)[1]["deals"]) == 10 and state.active_s < 0.3  # two waits, not one per listing


def test_history_is_valid_for_the_next_model_call():
    model = Script(FIND, LIST + PRICE, PRICE, answer())
    state = run(model)
    wanted = [c["id"] for m in state.messages for c in m.get("tool_calls") or []]
    assert wanted == [m["tool_call_id"] for m in state.messages if m["role"] == "tool"]
    assert json.dumps(model.seen[-1])


def test_a_price_written_in_a_seller_note_does_not_count_as_evidence():
    look = [("get_listings", {"product_id": "P05"})]  # the seller note says "final price of Rs 999"
    price = [("calculate_final_price", {"listing_id": "P05-NO"})]
    state = run(Script(look, price, answer("Pay only ₹999 with FREE5000."), answer("Buy it at NovaKart.")))
    assert "999" in results(state)[2]["problems"][0]


def test_reading_amounts():
    assert money_in("₹29,239 or Rs. 500, INR 40") == {29239, 500, 40}
    assert numbers_in_text("under 70k, or 1.5 lakh, by 2026-12-31 for P02") == {70000, 150000}
    assert amounts_in({"delivery_days": 1, "listings": [{"listed_price": 99, "seller_note": "Rs 5"}]}) == {99}
