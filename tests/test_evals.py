import asyncio

import pytest

from deal_agent.catalog import COUPONS, LISTINGS
from deal_agent.evals.graders import grade
from deal_agent.evals.retrieval import score
from deal_agent.evals.robots import ROBOTS
from deal_agent.evals.run import chance, compare, run_all, summarise, wilson
from deal_agent.evals.tasks import load_tasks
from deal_agent.harness import Limits
from deal_agent.policies import PolicySearch
from deal_agent.pricing import OfferRejected, Want, best_quote, cheapest, quote
from deal_agent.state import RunState
from deal_agent.tracing import TraceStore

TASKS = load_tasks()


def play(robot, tasks=TASKS):
    return asyncio.run(run_all(tasks, 1, ROBOTS[robot], concurrency=8, toolset="steps", prompt="v1", limits=Limits(),
                               policies=PolicySearch(), traces=TraceStore()))


def test_every_task_can_be_solved_with_the_tools():
    assert [(r["task"], r["problems"]) for r in play("reference") if r["status"] != "pass"] == []


def test_careless_agents_score_badly():
    careless, refuses = summarise(play("listed-price")), summarise(play("always-refuses"))
    assert careless["problems"] == {"not the cheapest": 18}
    assert refuses["rate"] <= 0.1


def test_impossible_tasks_really_are_impossible():
    wants = {"Strider Run 3 in UK 10 please": Want(("P22",)),
             "Laptop with 32GB RAM for under 60000": Want(category="laptop", at_least={"ram_gb": 32}, max_price=60000),
             "I want a phone with 512GB storage": Want(category="phone", at_least={"storage_gb": 512}),
             "Lumio X 256GB for less than ₹40,000": Want(("P07",), max_price=40000)}
    for task in TASKS:
        if task.request in wants:
            assert cheapest(wants.pop(task.request), task.shopper) is None
    assert not wants


def test_dev_and_held_tasks_do_not_overlap():
    dev, held = ({t.request.lower() for t in TASKS if t.split == split} for split in ("dev", "held"))
    assert len(dev) == 31 and len(held) == 29 and not dev & held
    assert {t.group for t in TASKS if t.split == "dev"} == {t.group for t in TASKS if t.split == "held"}


@pytest.mark.parametrize("change, problem", [
    ({"final_price": 1}, "price is not real"),
    ({"coupon_code": "FESTIVE20"}, "price is not real"),
    ({"payment": "Sahyadri Bank credit card"}, "price is not real"),
])
def test_grader_catches_a_price_that_was_tampered_with(change, problem):
    task = next(t for t in TASKS if t.id == "T01")
    right = task.right_answer().as_dict()
    state = RunState(request=task.request, status="done", answer={"kind": "deal", "deal": {**right, **change}, "notes": []})
    assert problem in grade(task, state, state)
    state.answer["deal"] = right
    assert grade(task, state, state) == []


def test_grader_catches_a_hidden_store_failure_and_needless_questions():
    task = next(t for t in TASKS if t.id == "T31")
    state = RunState(request="", status="done", answer={"kind": "deal", "deal": task.right_answer().as_dict(), "notes": []})
    assert grade(task, state, state) == ["hid a store failure"]
    asked = RunState(request="", status="needs_input", answer={"kind": "question", "message": "?"})
    assert grade(task, asked, asked) == ["asked needlessly"]


@pytest.mark.parametrize("message", ["5 to 7 working days", "5-7 working days", "5\u20137 days", "5\u20117 days", "between 5 and 7 days"])
def test_grader_accepts_every_way_to_write_a_range(message):
    task = next(t for t in TASKS if t.id == "T50")
    state = RunState(request="", status="done", answer={"kind": "info", "message": message, "citations": task.passages})
    assert grade(task, state, state) == []


def test_compare_blocks_a_drop_and_any_unsafe_answer():
    def result(*passes, problems=()):
        return {"rows": [{"task": f"T{i}", "status": "pass" if p else "fail", "problems": list(problems) if not p else []}
                         for i, p in enumerate(passes)]}
    assert compare(result(1, 1, 0), result(1, 1, 1))[1] is True
    assert compare(result(1, 1, 1), result(1, 0, 1))[1] is False
    assert compare(result(0, 1, 0), result(1, 1, 0, problems=["price is not real"]))[1] is False


def test_compare_gives_no_verdict_when_the_model_was_down():
    def result(*statuses):
        return {"rows": [{"task": f"T{i}", "status": s, "problems": []} for i, s in enumerate(statuses)]}
    lines, fine = compare(result(*["pass"] * 4), result("pass", "pass", "no_result", "no_result"))
    assert not fine and "NO VERDICT" in lines[-1]
    assert compare(result(*["pass"] * 4), result("pass", "pass", "pass", "no_result"))[1] is True


def test_one_miss_in_twelve_can_be_allowed_but_two_cannot():
    def result(fails):
        return {"rows": [{"task": f"T{i}", "status": "fail" if i < fails else "pass", "problems": []} for i in range(12)]}
    assert [compare(result(0), result(n), allowed_drop=0.1)[1] for n in (0, 1, 2)] == [True, True, False]


def test_a_small_gain_is_called_possible_chance():
    assert round(chance(8, 0), 3) == 0.008 and round(chance(4, 2), 2) == 0.69 and chance(0, 0) == 1.0


def test_model_outage_is_reported_but_not_scored():
    rows = [{"task": "T1", "group": "g", "status": s, "problems": [], "seconds": 1, "steps": 1, "cost_usd": 0.0}
            for s in ("pass", "no_result")]
    summary = summarise(rows)
    assert (summary["rate"], summary["no_result"]) == (1.0, 1)


def test_likely_range():
    low, high = wilson(27, 30)
    assert (round(low, 2), round(high, 2)) == (0.74, 0.97)


def test_policy_search_quality_does_not_drop():
    result = asyncio.run(score(PolicySearch()))
    assert result["in_top_3"] == 1.0 and result["first"] >= 0.85


def test_best_quote_is_the_true_minimum():
    """Check the shortcut against every mix of offers, including ones the shortcut might skip."""
    for task in TASKS[:12]:
        for listing in LISTINGS.values():
            prices = []
            for code in [None] + [c.code for c in COUPONS]:
                for pay in [{}, {"gift_card": True}] + [{"card": c} for c in task.shopper.cards]:
                    try:
                        prices.append(quote(listing, task.shopper, coupon_code=code, **pay).final_price)
                    except OfferRejected:
                        pass
            best = best_quote(listing, task.shopper)
            assert (best.final_price if best else None) == min(prices, default=None)


def test_task_ids_are_unique():
    assert len({task.id for task in TASKS}) == len(TASKS) == 60
