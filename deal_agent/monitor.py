"""Turns traces into numbers and alerts.

    python -m deal_agent.monitor             show the last 24 hours
    python -m deal_agent.monitor --check     exit code 1 if something needs attention (for cron or CI)
"""

from __future__ import annotations

import argparse
import json
import math
import os
import sys
import time
from collections import Counter
from dataclasses import asdict, dataclass

import httpx

from . import env
from .tracing import TraceStore


@dataclass(frozen=True)
class Alert:
    name: str
    value: str
    limit: str
    do: str  # an alert that does not say what to do next gets ignored


@dataclass(frozen=True)
class Rules:
    min_runs: int = 10  # one bad run out of two is not a 50% outage
    stopped: float = 0.10
    invented: float = 0.15
    store_down: float = 0.20
    retried: float = 0.10
    p95_s: float = 45.0
    cost_per_answer_usd: float = 0.02
    daily_spend_usd: float = 1.0


def percentile(values: list[float], share: float) -> float | None:
    ordered = sorted(values)
    return ordered[max(math.ceil(len(ordered) * share) - 1, 0)] if ordered else None


def metrics(traces: TraceStore, hours: float = 24, source: str = "app") -> dict:
    since = time.time() - hours * 3600
    runs = traces.query("SELECT * FROM runs WHERE started >= ? AND source = ?", (since, source))
    spans = traces.query("SELECT s.* FROM spans s JOIN runs r USING (run_id) WHERE r.started >= ? AND r.source = ?",
                         (since, source))
    left = [r for r in runs if r["stop_reason"] == "shopper left"]  # their choice, so not a failure of ours
    ended = [r for r in runs if r["status"] in ("done", "stopped") and r not in left]
    answered = [r for r in ended if r["status"] == "done"]
    down = Counter(store for r in runs for store in json.loads(r["state"])["unavailable"])
    rejected = {s["run_id"] for s in spans if s["outcome"] == "rejected"}
    tools = {}
    for name in sorted({s["name"] for s in spans if s["kind"] == "tool"}):
        calls = [s for s in spans if s["kind"] == "tool" and s["name"] == name]
        tools[name] = {"calls": len(calls), "not_ok": sum(s["outcome"] != "ok" for s in calls),
                       "p95_ms": round(percentile([s["ms"] for s in calls], 0.95), 1)}
    model_calls = [s for s in spans if s["kind"] == "model"]
    model_ms = sum(s["ms"] for s in spans if s["kind"] == "model")
    spend = sum(r["cost_usd"] for r in runs)
    return {
        "hours": hours, "runs": len(runs), "answered": len(answered), "stopped": len(ended) - len(answered),
        "shopper_left": len(left), "waiting_for_user": sum(r["status"] == "needs_input" for r in runs),
        "stop_reasons": dict(Counter((r["stop_reason"] or "").split(":")[0] for r in ended if r["stop_reason"])),
        "p50_s": percentile([r["active_s"] for r in ended], 0.5), "p95_s": percentile([r["active_s"] for r in ended], 0.95),
        "model_share_of_time": round(model_ms / 1000 / (sum(r["active_s"] for r in runs) or 1), 2),
        "tokens_in": sum(r["tokens_in"] for r in runs), "tokens_out": sum(r["tokens_out"] for r in runs),
        "tokens_cached": sum(s["tokens_cached"] or 0 for s in spans),
        "model_calls": len(model_calls), "model_calls_retried": sum(bool(s["retries"]) for s in model_calls),
        "spend_usd": round(spend, 6), "runs_with_unknown_cost": sum(not r["cost_known"] for r in runs),
        "cost_per_answer_usd": round(spend / len(answered), 6) if answered else None,
        "runs_with_a_rejected_answer": len(rejected), "store_failures": dict(down), "tools": tools,
    }


def alerts(m: dict, rules: Rules = Rules()) -> list[Alert]:
    found, ended, runs = [], m["answered"] + m["stopped"], m["runs"]
    if ended >= rules.min_runs:
        if (share := m["stopped"] / ended) > rules.stopped:
            top = max(m["stop_reasons"], key=m["stop_reasons"].get, default="unknown")
            found.append(Alert("Runs ending without an answer", f"{share:.0%}", f"{rules.stopped:.0%}",
                               f"Most common reason: {top}. Open one of those runs and read its last step."))
        if m["p95_s"] > rules.p95_s:
            found.append(Alert("Slow answers", f"p95 {m['p95_s']:.0f}s", f"{rules.p95_s:.0f}s",
                               f"Models take {m['model_share_of_time']:.0%} of the time. Check that share first."))
        if (m["cost_per_answer_usd"] or 0) > rules.cost_per_answer_usd:
            found.append(Alert("Cost per answer is high", f"${m['cost_per_answer_usd']:.4f}", f"${rules.cost_per_answer_usd}",
                               "Look for runs with many steps or large tool results."))
    if runs >= rules.min_runs:
        if (share := m["runs_with_a_rejected_answer"] / runs) > rules.invented:
            found.append(Alert("Answers rejected by the price check", f"{share:.0%}", f"{rules.invented:.0%}",
                               "The model is stating things the tools did not return. Did the prompt or model change?"))
        for store, count in m["store_failures"].items():
            if count / runs > rules.store_down:
                found.append(Alert(f"{store} is failing", f"{count / runs:.0%} of runs", f"{rules.store_down:.0%}",
                                   "Check that store's connection. Shoppers are being told it was not checked."))
    if m["model_calls"] >= rules.min_runs and (share := m["model_calls_retried"] / m["model_calls"]) > rules.retried:
        found.append(Alert("The model often needs a retry", f"{share:.0%} of calls", f"{rules.retried:.0%}",
                           "Open a slow run and read its retries. Shoppers wait longer, even when the answer arrives."))
    if m["runs_with_unknown_cost"]:
        found.append(Alert("Cost is unknown for some runs", str(m["runs_with_unknown_cost"]), "0",
                           "Add the model's price to PRICES in models.py. Until then the spend shown is too low."))
    if m["spend_usd"] > rules.daily_spend_usd * 0.8:
        found.append(Alert("Close to the daily spend limit", f"${m['spend_usd']:.2f}", f"${rules.daily_spend_usd:.2f}",
                           "New questions are refused at the limit."))
    return found


class AlertSender:
    """Sends an alert when it starts, not every minute while it lasts."""

    def __init__(self, webhook: str | None = None, post=None):
        self.webhook, self._post, self._active = webhook, post or self._http_post, set()

    async def _http_post(self, body: dict) -> None:
        async with httpx.AsyncClient() as client:
            (await client.post(self.webhook, json=body, timeout=10)).raise_for_status()

    async def update(self, current: list[Alert]) -> list[Alert]:
        new = [a for a in current if a.name not in self._active]
        still_active = {a.name for a in current} & self._active
        for alert in new:
            print(f"ALERT {alert.name}: {alert.value} (limit {alert.limit}). {alert.do}", file=sys.stderr, flush=True)
            if self.webhook:
                try:
                    await self._post({"text": f"{alert.name}: {alert.value} (limit {alert.limit}). {alert.do}"})
                except httpx.HTTPError as error:
                    print(f"alert not delivered, will try again: {type(error).__name__}", file=sys.stderr, flush=True)
                    continue  # not marked active, so the next round sends it again
            still_active.add(alert.name)
        self._active = still_active
        return new


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--hours", type=float, default=24)
    parser.add_argument("--source", default="app", choices=["app", "eval", "load-test"])
    parser.add_argument("--db", help="trace file; default is DEAL_DB")
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    env.load()
    numbers = metrics(TraceStore(args.db or os.environ.get("DEAL_DB") or env.home() / "data" / "traces.db"), args.hours, args.source)
    found = alerts(numbers)
    print(json.dumps({"metrics": numbers, "alerts": [asdict(a) for a in found]}, indent=1))
    return 1 if args.check and found else 0


if __name__ == "__main__":
    sys.exit(main())
