"""Sends many simulated shoppers through the real web app, with a scripted model instead of a paid one.

    python scripts/load_test.py --shoppers 1000 --at-once 100

This measures our own code: the harness, tools, tracing and web layer. It says nothing about real users or about how
fast a real model is. Model calls take a fixed 0.3 s, stores 0.05 s, and 5% of model calls fail with "busy".
"""

from __future__ import annotations

import argparse
import asyncio
import json
import random
import sys
import tempfile
import time
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).parents[1]))
from deal_agent.api import create_app
from deal_agent.catalog import LISTINGS, PRODUCTS
from deal_agent.models import FallbackModel, ModelBusy, Reply, Usage
from deal_agent.monitor import percentile
from deal_agent.pricing import Shopper, Want, cheapest
from deal_agent.tracing import TraceStore

BUYABLE = sorted({l.product_id for l in LISTINGS.values() if l.in_stock})


class Pretend:
    name = "pretend"

    def __init__(self, busy: float):
        self.busy, self.calls, self.failed, self.rng = busy, 0, 0, random.Random(7)

    async def complete(self, messages, tools, timeout_s) -> Reply:
        self.calls += 1
        await asyncio.sleep(0.3)
        if self.rng.random() < self.busy:
            self.failed += 1
            raise ModelBusy("503")
        product = messages[1]["content"].split("|")[1]
        turn = sum(m["role"] == "assistant" for m in messages)
        name, args = [("search_products", {"query": PRODUCTS[product].name}), ("compare_deals", {"product_ids": [product]}),
                      ("submit_answer", {"kind": "deal", "quote_id": "Q1", "message": "Here is the best deal."})][min(turn, 2)]
        call = {"id": f"c{turn}", "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}
        return Reply({"role": "assistant", "content": None, "tool_calls": [call]}, self.name, Usage(1000, 50, 0, 0.0003))


async def main(shoppers: int, at_once: int, busy: float) -> int:
    with tempfile.TemporaryDirectory() as folder:
        traces, model = TraceStore(Path(folder) / "traces.db"), Pretend(busy)
        app = create_app(FallbackModel([model], retries=3, wait_s=0.2), traces, per_minute=10**9, at_once=at_once)
        gate, times, wrong = asyncio.Semaphore(at_once), [], []

        async def one(client: httpx.AsyncClient, number: int) -> None:
            product = BUYABLE[number % len(BUYABLE)]
            async with gate:
                started = time.perf_counter()
                response = await client.post("/v1/ask", json={"message": f"|{product}| {PRODUCTS[product].name}"})
                times.append(time.perf_counter() - started)
            deal = (response.json().get("answer") or {}).get("deal") if response.status_code == 200 else None
            right = cheapest(Want((product,)), Shopper())
            if not deal or (deal["product_id"], deal["final_price"]) != (product, right.final_price):
                wrong.append((number, response.status_code, deal and deal["product_id"]))

        started = time.perf_counter()
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://test", timeout=120) as client:
            await asyncio.gather(*(one(client, i) for i in range(shoppers)))
        took = time.perf_counter() - started
        [saved] = traces.query("SELECT count(*) AS runs, sum(status = 'done') AS done, sum(cost_usd) AS cost FROM runs")
        [spans] = traces.query("SELECT sum(cost_usd) AS cost FROM spans")
    print(f"{shoppers} simulated shoppers, {at_once} at once: {took:.1f} s, {shoppers / took:.0f} answers a second")
    print(f"time per answer: p50 {percentile(times, 0.5):.2f} s, p95 {percentile(times, 0.95):.2f} s (the model alone needs 0.90 s)")
    print(f"model calls {model.calls}, of which {model.failed} failed as busy and were retried")
    print(f"wrong or missing answers: {len(wrong)} {wrong[:3] or ''}")
    print(f"saved runs {saved['runs']}, finished {saved['done']}, cost adds up: {abs(saved['cost'] - spans['cost']) < 1e-9}")
    return 1 if wrong or saved["done"] != shoppers else 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--shoppers", type=int, default=1000)
    parser.add_argument("--at-once", type=int, default=100)
    parser.add_argument("--busy", type=float, default=0.05)
    args = parser.parse_args()
    sys.exit(asyncio.run(main(args.shoppers, args.at_once, args.busy)))
