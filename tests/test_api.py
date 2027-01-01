import json

import pytest
from fastapi.testclient import TestClient
from helpers import Script

from deal_agent.api import RateLimit, create_app
from deal_agent.models import ModelError
from deal_agent.state import RunState
from deal_agent.tracing import TraceStore

FIND = [("search_products", {"query": "Orbit Nova 5 256GB"})]
COMPARE = [("compare_deals", {"product_ids": ["P02"]})]
ANSWER = [("submit_answer", {"kind": "deal", "quote_id": "Q1", "message": "Buy it at NovaKart."})]
ASK = {"message": "Cheapest Orbit Nova 5 256GB?", "cards": [{"bank": "Kaveri Bank", "card_type": "credit"}]}


@pytest.fixture(autouse=True)
def clean_settings(monkeypatch, tmp_path):
    monkeypatch.setenv("DEAL_HOME", str(tmp_path))  # no .env there, so tests can never use a real key
    for name in ("ADMIN_TOKEN", "DEAL_MODEL", "GEMINI_API_KEY", "OPENAI_API_KEY", "ALERT_WEBHOOK_URL", "DEAL_DAILY_USD",
                 "DEAL_ONLINE", "DEAL_PERSON_DAILY", "DEAL_EVERYONE_DAILY"):
        monkeypatch.delenv(name, raising=False)


def client(*steps, traces=None, **more):
    return TestClient(create_app(Script(*steps), traces or TraceStore(), **more))


def test_ask_then_read_the_trace():
    with client(FIND, COMPARE, ANSWER) as c:
        run = c.post("/v1/ask", json=ASK).json()
        assert run["status"] == "done" and run["answer"]["deal"]["final_price"] == 29239
        trace = c.get(f"/v1/runs/{run['run_id']}").json()
        assert [s["name"] for s in trace["spans"] if s["kind"] == "tool"] == ["search_products", "compare_deals", "submit_answer"]
        assert c.get("/v1/runs").json()[0]["run_id"] == run["run_id"]
        assert c.get("/v1/metrics").json()["metrics"]["answered"] == 1


def test_provider_error_text_is_not_shown_to_shoppers():
    with client(ModelError("HTTP 400 project-1234 internal details")) as c:
        run = c.post("/v1/ask", json=ASK).json()
        assert run["stop_reason"] == "model problem" and "1234" not in json.dumps(run)
        assert "1234" in c.get("/v1/runs").json()[0]["stop_reason"]


def test_products_show_the_lowest_price_that_can_be_bought():
    with client(FIND) as c:
        products = {p["name"]: p for p in c.get("/v1/products").json()}
    assert len(products) == 30
    assert products["Orbit Nova 5 256GB"]["price"] == 31369
    assert products["Echoo Buds 2"]["price"] == 4149  # NovaKart lists it lower, but it is sold out there
    assert products["Strider Run 3 Size 10"]["price"] is None


def test_question_and_reply():
    with client([("ask_user", {"question": "Which size?"})], FIND, COMPARE, ANSWER) as c:
        run = c.post("/v1/ask", json={"message": "a phone"}).json()
        assert run["answer"] == {"kind": "question", "message": "Which size?"}
        path = f"/v1/runs/{run['run_id']}/reply"
        assert c.post(path, json={"message": "256GB"}).json()["status"] == "done"
        assert c.post(path, json={"message": "again"}).status_code == 409


def events(response):
    return [json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: ")]


def test_stream_shows_each_step_then_the_answer():
    with client(FIND, COMPARE, ANSWER) as c:
        got = events(c.post("/v1/ask/stream", json=ASK))
        assert [e["type"] for e in got] == ["thinking", "tool_start", "tool_end"] * 3 + ["end"]
        assert got[5]["deals"][0] == {"store": "NovaKart", "product": "Orbit Nova 5 256GB", "final_price": 29239}
        assert "seller_note" not in json.dumps(got)
        assert got[-1]["run"]["answer"]["deal"]["final_price"] == 29239
        bad = events(c.post(f"/v1/runs/{got[-1]['run']['run_id']}/reply/stream", json={"message": "x"}))
        assert bad == [{"type": "error", "message": "That run is not waiting for a reply."}]


def test_limits_on_use():
    with client(FIND, COMPARE, ANSWER, per_minute=1) as c:
        assert c.post("/v1/ask", json=ASK).status_code == 200
        refused = c.post("/v1/ask", json=ASK)
        assert refused.status_code == 429 and int(refused.headers["retry-after"]) > 0


def test_daily_spend_limit_stops_new_questions():
    traces = TraceStore()
    traces.save(RunState(request="x", status="done", cost_usd=1.5))
    with client(FIND, traces=traces) as c:
        assert c.post("/v1/ask", json=ASK).status_code == 503


def test_traces_need_the_token_when_one_is_set(monkeypatch):
    monkeypatch.setenv("ADMIN_TOKEN", "s3cret")
    with client(FIND) as c:
        assert c.get("/v1/runs").status_code == 401
        assert c.get("/v1/runs", headers={"Authorization": "Bearer wrong"}).status_code == 401
        assert c.get("/v1/runs", headers={"Authorization": "Bearer s3cret"}).status_code == 200


def test_starts_without_a_key_and_says_what_is_missing():
    with TestClient(create_app(traces=TraceStore())) as c:
        assert c.get("/").status_code == 200
        assert "GEMINI_API_KEY is not set" in c.get("/health").json()["problem"]
        assert c.post("/v1/ask", json=ASK).status_code == 503


def test_alert_check_survives_an_error_and_old_traces_are_deleted(monkeypatch):
    import asyncio
    traces, checks = TraceStore(), []
    traces.save(RunState(request="old", run_id="old", status="done"))
    traces.query("UPDATE runs SET updated = 0")
    traces.save(RunState(request="new", run_id="new", status="done"))
    real_sleep = asyncio.sleep

    def broken(*_args):
        checks.append(1)
        raise RuntimeError("bad data")
    monkeypatch.setattr("deal_agent.api.metrics", broken)
    monkeypatch.setattr("deal_agent.api.asyncio.sleep", lambda _s: real_sleep(0.01))
    with client(FIND, traces=traces) as c:
        for _ in range(20):
            c.get("/health")
            if len(checks) > 1:
                break
    assert len(checks) > 1
    assert [r["run_id"] for r in traces.query("SELECT run_id FROM runs")] == ["new"]


def test_rate_limit_forgets_old_clients():
    limit = RateLimit(5, 0.0)
    for number in range(10_050):
        limit.check(str(number))
    assert len(limit._hits) < 200


def test_eval_results_are_listed_in_order(tmp_path):
    for name in ("2-b", "1-a"):
        body = {"model": name, "summary": {}, "rows": [{"trial": 1}, {"trial": 3}]}
        (tmp_path / f"{name}.json").write_text(json.dumps(body))
    with client(FIND, results=tmp_path) as c:
        assert [(r["model"], r["runs_per_task"]) for r in c.get("/v1/evals").json()] == [("1-a", 3), ("2-b", 3)]


def test_only_the_demo_says_it_is_a_demo():
    with client(FIND) as c:
        assert c.get("/health").json()["demo"] is False
    model = Script(FIND)
    model.demo = True
    with TestClient(create_app(model, TraceStore())) as c:
        assert c.get("/health").json()["demo"] is True


def test_bad_input():
    with client(FIND) as c:
        assert c.post("/v1/ask", json={"message": ""}).status_code == 422
        assert c.post("/v1/ask", json={"message": "x" * 501}).status_code == 422
        assert c.get("/v1/runs/nope").status_code == 404


def test_online_visitors_get_their_own_trace_and_cannot_read_others():
    with client(FIND, COMPARE, ANSWER, online=True) as c:
        run = events(c.post("/v1/ask/stream", json=ASK))[-1]["run"]
        assert run["request"] == ASK["message"] and [s["kind"] for s in run["trace"]] == ["model", "tool"] * 3
        assert "saved" not in run
        assert c.get("/v1/runs").status_code == 401 and c.get(f"/v1/runs/{run['run_id']}").status_code == 401
        assert c.get("/v1/metrics").json()["metrics"]["answered"] == 1 and c.get("/v1/evals").status_code == 200
        assert c.get("/health").json()["online"] is True
        assert "s-maxage" in c.get("/static/app.js").headers["cache-control"]


def test_online_a_question_can_be_answered_on_another_server(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "the same key on both")
    with client([("ask_user", {"question": "Which size?"})], online=True) as first:
        run = events(first.post("/v1/ask/stream", json={"message": "a phone"}))[-1]["run"]
    path = f"/v1/runs/{run['run_id']}/reply/stream"
    with client(FIND, COMPARE, ANSWER, online=True) as second:
        changed = run["saved"].replace("a phone", "a laptop")
        assert changed != run["saved"]
        assert second.post(path, json={"message": "256GB", "saved": changed}).status_code == 409
        assert second.post(path.replace(run["run_id"], "0" * 12), json={"message": "x", "saved": run["saved"]}).status_code == 409
        done = events(second.post(path, json={"message": "256GB", "saved": run["saved"]}))[-1]["run"]
        assert done["status"] == "done" and done["answer"]["deal"]["final_price"] == 29269  # no card was given


def test_online_shares_out_the_free_quota(monkeypatch):
    monkeypatch.setenv("DEAL_PERSON_DAILY", "2")
    monkeypatch.setenv("DEAL_EVERYONE_DAILY", "3")
    with client(*[ModelError("busy")] * 9, online=True) as c:
        ask = lambda who: c.post("/v1/ask", json=ASK, headers={"x-real-ip": who})
        assert [ask("a").status_code for _ in range(3)] == [200, 200, 429]
        assert "come back tomorrow" in ask("a").json()["detail"]
        assert ask("b").status_code == 200
        assert "for today" in ask("c").json()["detail"]


def test_online_hides_provider_errors_in_the_trace():
    with client(ModelError("HTTP 400 project-1234 internal details"), online=True) as c:
        run = events(c.post("/v1/ask/stream", json=ASK))[-1]["run"]
        assert run["trace"] and "1234" not in json.dumps(run)


def test_online_without_a_key_replays_recorded_runs():
    with TestClient(create_app(traces=TraceStore(), online=True)) as c:
        assert c.get("/health").json()["recorded"] is True
        made = c.get("/v1/recorded").json()
        assert len(made["runs"]) == 5 and all(r["turns"][-1]["run"]["status"] == "done" for r in made["runs"])
        assert c.post("/v1/ask", json=ASK).status_code == 503
