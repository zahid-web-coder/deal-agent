"""Records real runs for the public page, which has no model key. Uses the model in .env, about 20 requests.

    .venv/bin/python scripts/record_demo.py
"""

import json
import sys
import time
from datetime import date
from pathlib import Path

from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from deal_agent.api import create_app
from deal_agent.tracing import TraceStore

KAVERI = [{"bank": "Kaveri Bank", "card_type": "credit"}]
QUESTIONS = [
    ("Phone, with a bank card", "Cheapest way to buy the Orbit Nova 5 with 256GB?", KAVERI, None),
    ("Gaming laptop under ₹70,000", "I need a laptop under ₹70,000 for gaming, with at least 16GB RAM and a dedicated graphics card. Cheapest one that fits.", [], None),
    ("It asks for a shoe size", "Cheap running shoes for me, any brand", [], "UK 9"),
    ("An expired coupon", "I have the coupon FESTIVE20 for NovaKart. Cheapest Lumio X Mini?", [], None),
    ("A return policy", "Can I return earbuds to TechTown after opening them?", [], None),
]


def listen(client: TestClient, path: str, body: dict) -> tuple[list, dict]:
    events, started, ended = [], time.perf_counter(), None
    with client.stream("POST", path, json=body) as response:
        response.raise_for_status()
        for line in response.iter_lines():
            if line.startswith("data: "):
                event = json.loads(line[6:])
                if event["type"] == "error":
                    raise SystemExit(f"Stopped: {event['message']}")
                if event["type"] == "end":
                    ended = event["run"]
                else:
                    events.append([round(time.perf_counter() - started, 2), event])
    ended.pop("saved", None) if ended["status"] != "needs_input" else None
    return events, ended


def main() -> None:
    found = []
    with TestClient(create_app(traces=TraceStore(), online=True)) as client:
        assert client.get("/health").json()["model"], "No model is set up in .env"
        for title, question, cards, reply in QUESTIONS:
            time.sleep(8)
            events, run = listen(client, "/v1/ask/stream", {"message": question, "cards": cards})
            turns = [{"events": events, "run": run}]
            if reply:
                assert run["status"] == "needs_input", f"{title}: expected a question back"
                events, last = listen(client, f"/v1/runs/{run['run_id']}/reply/stream", {"message": reply, "saved": run.pop("saved")})
                turns.append({"said": reply, "events": events, "run": last})
            assert turns[-1]["run"]["status"] == "done", f"{title}: {turns[-1]['run']['stop_reason']}"
            found.append({"title": title, "question": question, "cards": cards, "turns": turns})
            print(title, "|", turns[-1]["run"]["answer"]["message"][:150], "|", turns[-1]["run"]["steps"], "steps")
    out = Path(__file__).resolve().parents[1] / "deal_agent" / "recorded.json"
    out.write_text(json.dumps({"made": date.today().isoformat(), "runs": found}, ensure_ascii=False))
    print(out.name, out.stat().st_size // 1024, "KB")


if __name__ == "__main__":
    main()
