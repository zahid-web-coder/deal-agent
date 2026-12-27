"""Runs the web app with a scripted agent instead of an AI model: no key, no cost. For working on the page.

    python scripts/demo_server.py
"""

import asyncio
import sys
from pathlib import Path

import uvicorn

sys.path[:0] = [str(Path(__file__).parents[1]), str(Path(__file__).parents[1] / "tests")]
from helpers import Script

from deal_agent.api import create_app
from deal_agent.catalog import PRODUCTS
from deal_agent.tracing import TraceStore


class Demo(Script):
    """Follows one fixed plan, chosen by a word in the question."""

    name = "demo script (no AI)"
    demo = True  # the page shows a banner, so nobody takes these fixed answers for real ones

    def __init__(self):
        super().__init__()

    async def complete(self, messages, tools, timeout_s):
        await asyncio.sleep(0.9)
        asked = " ".join(m["content"].lower() for m in messages if m["role"] == "user")
        done = sum(m["role"] == "assistant" for m in messages)
        if "return" in asked:
            plan = [[("search_policies", {"query": asked[:80]})],
                    [("submit_answer", {"kind": "info", "message": "Yes, within 7 days, if the ear tips are unused.",
                                        "citations": ["techtown/opened-earphones-and-earbuds"]})]]
        elif "shoes" in asked and "size" not in asked:
            plan = [[("ask_user", {"question": "Which UK size do you wear?"})]]
        else:
            word = "laptop" if "laptop" in asked else "shoes" if "shoes" in asked else "Orbit Nova 5 256GB"
            ids = {"laptop": ["P12", "P13"], "shoes": ["P20", "P25"]}.get(word, ["P02"])
            plan = [[("search_products", {"query": word})], [("compare_deals", {"product_ids": ids})],
                    [("submit_answer", {"kind": "deal", "quote_id": "Q1", "message":
                                        "This is the lowest final price for what you asked, after every offer."})]]
            done -= "ask_user" in str(messages)  # the question about the size was one turn
            assert all(i in PRODUCTS for i in ids)
        self.steps = [plan[min(done, len(plan) - 1)]]
        return await super().complete(messages, tools, timeout_s)


if __name__ == "__main__":
    uvicorn.run(create_app(Demo(), TraceStore(), per_minute=1000), port=8765, log_level="warning")
