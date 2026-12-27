import asyncio

import httpx

from deal_agent.monitor import Alert, AlertSender, Rules, alerts, metrics, percentile
from deal_agent.state import RunState
from deal_agent.tracing import TraceStore

GOOD = {"status": "done", "active_s": 2.0, "cost_usd": 0.001, "tokens_in": 100, "tokens_out": 10}


def numbers(*runs):
    traces = TraceStore()
    for changes in runs:
        traces.save(RunState(request="x", **{**GOOD, **changes}))
    return metrics(traces)


def names(m, **rules):
    return [a.name for a in alerts(m, Rules(**rules))]


def test_healthy_traffic_raises_nothing():
    m = numbers(*[{}] * 20)
    assert (m["runs"], m["answered"], m["stopped"], m["cost_per_answer_usd"]) == (20, 20, 0, 0.001)
    assert names(m) == []


def test_no_traffic_is_not_an_error():
    assert names(numbers()) == []


def test_each_problem_raises_its_own_alert():
    stopped = {"status": "stopped", "stop_reason": "step limit"}
    assert names(numbers(*[{}] * 15, *[stopped] * 5)) == ["Runs ending without an answer"]
    assert names(numbers(*[{"active_s": 60.0}] * 20)) == ["Slow answers"]
    assert names(numbers(*[{"cost_usd": 0.03}] * 20)) == ["Cost per answer is high"]
    assert names(numbers(*[{"unavailable": ["TechTown"]}] * 10, *[{}] * 10)) == ["TechTown is failing"]
    assert names(numbers({"cost_known": False})) == ["Cost is unknown for some runs"]
    assert names(numbers({"cost_usd": 0.9})) == ["Close to the daily spend limit"]


def test_retries_are_recorded_and_raise_an_alert():
    traces = TraceStore()
    state = RunState(request="x", **GOOD)
    traces.save(state)
    for number in range(20):
        with traces.span(state.run_id, 1, "model", "m") as span:
            span.retries = ["after 20.0 s: ReadTimeout"] if number < 5 else []
    m = metrics(traces)
    assert (m["model_calls"], m["model_calls_retried"]) == (20, 5)
    assert names(m) == ["The model often needs a retry"]


def test_people_leaving_is_not_an_outage():
    m = numbers(*[{}] * 15, *[{"status": "stopped", "stop_reason": "shopper left"}] * 5)
    assert (m["shopper_left"], m["stopped"], names(m)) == (5, 0, [])


def test_two_bad_runs_out_of_three_is_too_few_to_wake_anyone():
    assert names(numbers({}, *[{"status": "stopped", "stop_reason": "step limit"}] * 2)) == []


def test_alert_is_sent_once_and_again_only_after_it_clears():
    sent, alert = [], Alert("Slow answers", "60s", "45s", "Look.")

    async def post(body):
        sent.append(body["text"])

    async def go():
        sender = AlertSender("http://hook", post)
        for current in ([alert], [alert], [], [alert]):
            await sender.update(current)
    asyncio.run(go())
    assert len(sent) == 2 and "Look." in sent[0]


def test_alert_that_could_not_be_delivered_is_tried_again():
    tries = []

    async def post(body):
        tries.append(body)
        if len(tries) == 1:
            raise httpx.ConnectError("down")

    async def go():
        sender = AlertSender("http://hook", post)
        for _ in range(3):
            await sender.update([Alert("Slow answers", "60s", "45s", "Look.")])
    asyncio.run(go())
    assert len(tries) == 2


def test_percentile():
    assert percentile(list(range(1, 101)), 0.95) == 95
    assert percentile([], 0.5) is None
