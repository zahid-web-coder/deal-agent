"""The web app: ask a question, answer the agent's question, read any trace, watch the numbers."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import logging
import os
import secrets
import time
from collections import defaultdict, deque
from contextlib import asynccontextmanager
from dataclasses import asdict
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import env
from .catalog import CARD_OFFERS, LISTINGS, PRODUCTS, STORES
from .harness import Agent
from .models import Model, ModelError, from_env
from .monitor import AlertSender, Rules, alerts, metrics
from .policies import PolicySearch
from .pricing import Card, Shopper
from .state import RunState
from .tools import Toolbox
from .tracing import TraceStore

log = logging.getLogger("deal_agent")
WEB = Path(__file__).parent / "web"
RECORDED = Path(__file__).parent / "recorded.json"
KNOWN_CARDS = sorted({(o.bank, o.card_type) for o in CARD_OFFERS})


class CardIn(BaseModel):
    bank: str
    card_type: str


class Ask(BaseModel):
    message: str = Field(min_length=2, max_length=500)
    cards: list[CardIn] = Field(default_factory=list, max_length=5)
    new_to: list[str] = Field(default_factory=list, max_length=4)


class Reply(BaseModel):
    message: str = Field(min_length=1, max_length=500)
    saved: str | None = Field(default=None, max_length=300_000)  # the paused run, when the browser carries it


def progress(event: dict) -> dict:
    """What a shopper may see of a step while it happens: which stores were checked and the prices found."""
    if event["type"] != "tool_end":
        return {k: v for k, v in event.items() if k != "args"}
    result = event["result"].get("result", event["result"])  # a repeated call wraps the earlier result
    deals = result.get("deals") or ([result] if "final_price" in result else [])
    return {"type": "tool_end", "step": event["step"], "name": event["name"], "outcome": event["outcome"],
            "found": len(result.get("products") or result.get("passages") or result.get("deals") or []),
            "deals": [{k: d[k] for k in ("store", "product", "final_price")} for d in deals],
            "listed": [{"store": l["store"], "price": l["listed_price"], "in_stock": l["in_stock"]}
                       for l in result.get("listings", [])],
            "store": result.get("store") if "coupons" in result else None,
            "down": result.get("stores_that_did_not_answer", []), "error": result.get("error")}


class RateLimit:
    """At most `count` requests per client in `seconds`. Kept in memory, so it is for one server process."""

    def __init__(self, count: int, seconds: float):
        self.count, self.seconds, self._hits = count, seconds, defaultdict(deque)

    def check(self, client: str, message: str | None = None) -> None:
        now = time.monotonic()
        if len(self._hits) > 10_000:  # forget people who have not asked for a while
            for name in [name for name, times in self._hits.items() if now - times[-1] > self.seconds]:
                del self._hits[name]
        hits = self._hits[client]
        while hits and now - hits[0] > self.seconds:
            hits.popleft()
        if len(hits) >= self.count:
            wait = int(self.seconds - (now - hits[0])) + 1
            raise HTTPException(429, message or f"Too many questions. Try again in {wait} seconds.", {"Retry-After": str(wait)})
        hits.append(now)


class Seal:
    """Signs a paused run, so a visitor's browser can carry it to whichever server answers next, but cannot change it."""

    def __init__(self, secret: str):
        self._key = hashlib.sha256(f"paused run:{secret}".encode()).digest()

    def _sign(self, text: str) -> str:
        return hmac.new(self._key, text.encode(), "sha256").hexdigest()

    def close(self, state: RunState) -> str:
        text = json.dumps(state.as_dict())
        return f"{self._sign(text)}.{text}"

    def open(self, saved: str) -> RunState | None:
        sign, _, text = saved.partition(".")
        return RunState.from_dict(json.loads(text)) if hmac.compare_digest(sign.encode(), self._sign(text).encode()) else None


class Files(StaticFiles):
    """Lets the network in front of the server keep a copy of the page's files."""

    def file_response(self, *args, **kwargs):
        response = super().file_response(*args, **kwargs)
        response.headers["Cache-Control"] = "public, max-age=600, s-maxage=86400"
        return response


def public(state: RunState) -> dict:
    # A provider's own error text stays in the trace. The shopper sees only the kind of problem.
    reason = state.stop_reason and state.stop_reason.split(":")[0]
    return {"run_id": state.run_id, "status": state.status, "answer": state.answer, "stop_reason": reason,
            "steps": state.step, "seconds": round(state.active_s, 2),
            "cost_usd": round(state.cost_usd, 6) if state.cost_known else None}


def create_app(model: Model | None = None, traces: TraceStore | None = None, *, results: Path | None = None,
               per_minute: int = 10, at_once: int = 8, online: bool | None = None) -> FastAPI:
    """`online` is for a public website: people see only their own runs, and the free model quota is shared out."""
    env.load()
    online = os.environ.get("DEAL_ONLINE") == "1" if online is None else online
    day = RateLimit(int(os.environ.get("DEAL_PERSON_DAILY", "15")), 86400)
    everyone = RateLimit(int(os.environ.get("DEAL_EVERYONE_DAILY", "120")), 86400)
    seal = Seal(os.environ.get("GEMINI_API_KEY") or os.environ.get("OPENAI_API_KEY") or secrets.token_hex(16))
    traces = traces or TraceStore(os.environ.get("DEAL_DB") or env.home() / "data" / "traces.db")
    results = results or env.home() / "results"
    rules = Rules(daily_spend_usd=float(os.environ.get("DEAL_DAILY_USD", "1")))
    toolset, prompt = os.environ.get("DEAL_TOOLSET", "compact"), os.environ.get("DEAL_PROMPT", "v2")
    keep_days = float(os.environ.get("DEAL_KEEP_DAYS", "30"))
    limit, slots = RateLimit(6 if online else per_minute, 60), asyncio.Semaphore(at_once)
    problem, policies = None, PolicySearch()
    if model is None:
        try:
            model = from_env()
        except ModelError as error:
            problem = str(error)
    recorded = online and model is None and RECORDED.exists()

    def agent(**more) -> Agent:
        if model is None:
            raise HTTPException(503, "The AI is not connected right now." if online else f"No model is set up. {problem}")
        return Agent(model, Toolbox(policies=policies, toolset=toolset), traces=traces, prompt=prompt, **more)

    def finished(state: RunState) -> dict:
        """Online, the browser keeps its own trace, because the next request may reach another server."""
        if not online:
            return public(state)
        trace = spans_of(state.run_id)
        for span in trace:
            if span["kind"] == "model" and span["outcome"] != "ok":
                span["output"] = "The model did not answer."
            if span["retries"]:
                span["retries"] = json.dumps(["The model did not answer."] * len(json.loads(span["retries"])))
        mine = {**public(state), "request": state.request, "trace": trace}
        return mine | {"saved": seal.close(state)} if state.status == "needs_input" else mine

    def spans_of(run_id: str) -> list[dict]:
        return traces.query("SELECT * FROM spans WHERE run_id = ? ORDER BY started, id", (run_id,))

    def bring_back(run_id: str, body: Reply) -> None:
        if online and body.saved and traces.load(run_id) is None:
            state = seal.open(body.saved)
            if state is None or state.run_id != run_id:
                raise HTTPException(409, "That question has expired. Please ask again.")
            traces.save(state)

    def stream(start) -> StreamingResponse:
        """Sends each step as it happens (server-sent events), then the answer."""
        events: asyncio.Queue = asyncio.Queue()
        running = agent(on_event=lambda event: events.put_nowait(progress(event)))

        async def work() -> None:
            try:
                async with slots:
                    events.put_nowait({"type": "end", "run": finished(await start(running))})
            except ValueError as error:
                events.put_nowait({"type": "error", "message": str(error)})
            except Exception:
                events.put_nowait({"type": "error", "message": "Something went wrong on our side. Please try again."})
                raise

        async def lines():
            task = asyncio.create_task(work())
            try:
                while True:
                    event = await events.get()
                    yield f"data: {json.dumps(event)}\n\n"
                    if event["type"] in ("end", "error"):
                        return
            finally:
                task.cancel()  # the shopper closed the page, so stop paying for the answer
        return StreamingResponse(lines(), media_type="text/event-stream", headers={"Cache-Control": "no-store"})

    async def finish_old_runs() -> None:
        """Runs cut off by a restart are carried on. Older ones are closed, because nobody is waiting for them."""
        for row in traces.query("SELECT run_id, updated FROM runs WHERE status = 'running' AND source = 'app'"):
            if model is not None and time.time() - row["updated"] < 600:
                await agent().resume(row["run_id"])
            else:
                state = traces.load(row["run_id"])
                state.status, state.stop_reason = "stopped", "server restarted"
                traces.save(state)

    async def watch() -> None:
        sender = AlertSender(os.environ.get("ALERT_WEBHOOK_URL"))
        while True:
            try:
                traces.delete_older_than(keep_days)
                await sender.update(alerts(metrics(traces, 1), rules))
            except Exception:  # one bad minute must not switch the alerts off for good
                log.exception("The alert check failed. It runs again in a minute.")
            await asyncio.sleep(60)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        jobs = [asyncio.create_task(finish_old_runs()), asyncio.create_task(watch())]
        yield
        for job in jobs:
            job.cancel()

    app = FastAPI(title="Deal agent", lifespan=lifespan)

    async def allowed(request: Request) -> None:
        who = request.client.host if request.client else "unknown"
        if online:
            who = request.headers.get("x-real-ip") or who  # set by the host's own proxy
        limit.check(who)
        if online:
            day.check(who, "You have used today's questions. Please come back tomorrow.")
            everyone.check("all", "This free demo has answered all its questions for today. Please come back tomorrow.")
        if traces.spent_since(time.time() - 86400) >= rules.daily_spend_usd:
            raise HTTPException(503, "The daily spend limit is reached. Try again tomorrow.")

    def staff(request: Request) -> None:
        """Traces hold what people typed. Without a token they can be read only on this computer."""
        token = os.environ.get("ADMIN_TOKEN", "")
        given = request.headers.get("authorization", "").removeprefix("Bearer ")
        local = not online and request.client and request.client.host in ("127.0.0.1", "::1", "testclient")
        if not (secrets.compare_digest(given.encode(), token.encode()) if token else local):
            raise HTTPException(401, "Traces need the admin token.")

    @app.get("/", response_class=HTMLResponse)
    def page() -> str:
        html = (WEB / "index.html").read_text()
        return html.replace("<html ", "<html data-recorded ", 1) if recorded else html  # hides the question box at once

    @app.get("/health")
    def health() -> dict:
        shown = "The AI is not connected right now. Please try again later." if problem and online else problem
        if recorded:
            return {"ok": True, "model": None, "problem": None, "demo": False, "online": True, "recorded": True}
        return {"ok": model is not None, "model": model.name if model else None, "problem": shown,
                "demo": getattr(model, "demo", False), "online": online, "recorded": False}

    if recorded:
        @app.get("/v1/recorded")
        def recording() -> Response:
            """Real runs saved earlier, so the public page needs no key and cannot use up anyone's quota."""
            return Response(RECORDED.read_text(), media_type="application/json",
                            headers={"Cache-Control": "public, max-age=600, s-maxage=86400"})

    @app.get("/v1/options")
    def options() -> dict:
        return {"cards": [{"bank": b, "card_type": t} for b, t in KNOWN_CARDS], "stores": [s.name for s in STORES]}

    @app.get("/v1/products")
    def products() -> list[dict]:
        """What the shops sell, with the lowest listed price in stock."""
        lowest = {}
        for listing in LISTINGS.values():
            if listing.in_stock:
                lowest[listing.product_id] = min(listing.price, lowest.get(listing.product_id, listing.price))
        return [{"name": p.name, "category": p.category, "specs": p.specs, "price": lowest.get(p.id)} for p in PRODUCTS.values()]

    @app.post("/v1/ask", dependencies=[Depends(allowed)])
    async def ask(body: Ask) -> dict:
        shopper = Shopper(tuple(Card(c.bank, c.card_type) for c in body.cards), tuple(body.new_to))
        async with slots:
            return public(await agent().run(body.message, shopper))

    @app.post("/v1/ask/stream", dependencies=[Depends(allowed)])
    async def ask_stream(body: Ask) -> StreamingResponse:
        shopper = Shopper(tuple(Card(c.bank, c.card_type) for c in body.cards), tuple(body.new_to))
        return stream(lambda running: running.run(body.message, shopper))

    @app.post("/v1/runs/{run_id}/reply/stream", dependencies=[Depends(allowed)])
    async def reply_stream(run_id: str, body: Reply) -> StreamingResponse:
        bring_back(run_id, body)
        return stream(lambda running: running.reply(run_id, body.message))

    @app.post("/v1/runs/{run_id}/reply", dependencies=[Depends(allowed)])
    async def reply(run_id: str, body: Reply) -> dict:
        bring_back(run_id, body)
        async with slots:
            try:
                return public(await agent().reply(run_id, body.message))
            except ValueError as error:
                raise HTTPException(409, str(error)) from error

    @app.get("/v1/runs", dependencies=[Depends(staff)])
    def runs(limit: int = 30, source: str = "app") -> list[dict]:
        return traces.query(
            "SELECT run_id, started, request, status, stop_reason, steps, tool_calls, active_s, tokens_in, tokens_out, "
            "cost_usd, cost_known FROM runs WHERE source = ? ORDER BY started DESC LIMIT ?", (source, min(limit, 200)))

    @app.get("/v1/runs/{run_id}", dependencies=[Depends(staff)])
    def run(run_id: str) -> dict:
        state = traces.load(run_id)
        if state is None:
            raise HTTPException(404, "No such run.")
        return {**public(state), "request": state.request, "spans": spans_of(run_id)}

    open_to = [] if online else [Depends(staff)]  # totals and test results name nobody

    @app.get("/v1/metrics", dependencies=open_to)
    def numbers(hours: float = 24) -> dict:
        current = metrics(traces, hours)
        return {"metrics": current, "alerts": [asdict(a) for a in alerts(current, rules)]}

    @app.get("/v1/evals", dependencies=open_to)
    def evals() -> list[dict]:
        found = [json.loads(path.read_text()) for path in sorted(results.glob("*.json"))]
        return [{**{k: v for k, v in f.items() if k != "rows"}, "runs_per_task": max(row["trial"] for row in f["rows"])}
                for f in found if f.get("rows")]

    app.mount("/static", (Files if online else StaticFiles)(directory=WEB), name="static")
    return app
