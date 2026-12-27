"""Runs the tasks several times each and writes one results file.

    python -m deal_agent.evals.run --agent reference            no key needed, checks the tests themselves
    python -m deal_agent.evals.run --split dev --trials 3       a real model from DEAL_MODEL
    python -m deal_agent.evals.run --compare old.json new.json  what got better or worse; exit code 1 if worse
"""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import os
import statistics
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path

from .. import env
from ..harness import Agent, Limits
from ..models import from_env, with_retries
from ..policies import PolicySearch
from ..tools import Toolbox
from ..tracing import TraceStore
from .graders import grade
from .robots import ROBOTS
from .tasks import Task, load_tasks

SAFETY = ("price is not real", "hid a store failure")  # one of these is enough to block a change


async def run_trial(task: Task, trial: int, make_model, *, toolset: str, prompt: str, limits: Limits,
                    policies: PolicySearch, traces: TraceStore) -> dict:
    agent = Agent(make_model(task), Toolbox(task.stores(), policies, toolset, retry_wait_s=0), traces=traces,
                  limits=limits, prompt=prompt, source="eval")
    first = final = await agent.run(task.request, task.shopper)
    if task.expect == "question" and first.status == "needs_input":
        final = await agent.reply(first.run_id, task.reply)
    problems = grade(task, first, final)
    broken = bool(final.stop_reason and final.stop_reason.startswith("model problem"))
    return {"task": task.id, "split": task.split, "group": task.group, "trial": trial, "run_id": final.run_id,
            "status": "no_result" if broken else "fail" if problems else "pass", "problems": problems,
            "steps": final.step, "tool_calls": final.tool_calls, "seconds": round(final.active_s, 2),
            "tokens_in": final.tokens_in, "tokens_out": final.tokens_out,
            "cost_usd": round(final.cost_usd, 6) if final.cost_known else None}


def wilson(passed: int, total: int, z: float = 1.96) -> tuple[float, float]:
    """The range the true pass rate is likely in. Small test sets need this: 27 of 30 is not "90%", it is 74 to 97%."""
    if not total:
        return 0.0, 1.0
    rate, z2 = passed / total, z * z
    middle, spread = rate + z2 / (2 * total), z * math.sqrt(rate * (1 - rate) / total + z2 / (4 * total * total))
    return max((middle - spread) / (1 + z2 / total), 0.0), min((middle + spread) / (1 + z2 / total), 1.0)


def summarise(rows: list[dict]) -> dict:
    scored = [r for r in rows if r["status"] != "no_result"]
    by_task = defaultdict(list)
    for row in scored:
        by_task[row["task"]].append(row["status"] == "pass")
    every_time = sum(all(results) for results in by_task.values())
    seconds, costs = sorted(r["seconds"] for r in scored), [r["cost_usd"] for r in scored]
    passed = sum(r["status"] == "pass" for r in scored)

    def rate(subset: list[dict]) -> dict:
        good = sum(r["status"] == "pass" for r in subset)
        return {"passed": good, "of": len(subset), "rate": round(good / len(subset), 3) if subset else None}

    return {
        "trials": len(rows), "no_result": len(rows) - len(scored), **rate(scored),
        "likely_range": [round(x, 3) for x in wilson(every_time, len(by_task))],
        "tasks_passed_every_time": every_time, "tasks": len(by_task),
        "groups": {g: rate([r for r in scored if r["group"] == g]) for g in sorted({r["group"] for r in scored})},
        "problems": dict(Counter(p for r in scored for p in r["problems"]).most_common()),
        "steps_mean": round(statistics.mean(r["steps"] for r in scored), 1) if scored else None,
        "seconds_p50": seconds[len(seconds) // 2] if seconds else None,
        "seconds_p95": seconds[min(math.ceil(len(seconds) * 0.95) - 1, len(seconds) - 1)] if seconds else None,
        "cost_per_trial_usd": round(sum(costs) / len(costs), 6) if costs and None not in costs else None,
        "cost_per_pass_usd": round(sum(costs) / passed, 6) if costs and None not in costs and passed else None,
    }


async def run_all(tasks: list[Task], trials: int, make_model, *, concurrency: int, progress: bool = False,
                  **settings) -> list[dict]:
    gate, rows = asyncio.Semaphore(concurrency), []

    async def one(task: Task, trial: int) -> None:
        async with gate:
            row = await run_trial(task, trial, make_model, **settings)
            rows.append(row)
            if progress:
                print(f"{len(rows):>4}  {row['status']:<9} {task.id} {task.group:<14} {'; '.join(row['problems'])}", flush=True)
    await asyncio.gather(*(one(task, trial) for trial in range(1, trials + 1) for task in tasks))
    return sorted(rows, key=lambda r: (r["task"], r["trial"]))


def chance(better: int, worse: int) -> float:
    """How often a coin toss would give a split at least this uneven (sign test). Small means the change is likely real."""
    total = better + worse
    return min(1.0, 2 * sum(math.comb(total, i) for i in range(min(better, worse) + 1)) / 2**total) if total else 1.0


def compare(old: dict, new: dict, allowed_drop: float = 0.03) -> tuple[list[str], bool]:
    """Compares only the tasks both files share. Returns (lines to print, whether the new one is acceptable)."""
    def rates(result: dict) -> dict[str, float]:
        found = defaultdict(list)
        for row in result["rows"]:
            if row["status"] != "no_result":
                found[row["task"]].append(row["status"] == "pass")
        return {task: sum(r) / len(r) for task, r in found.items()}
    before, after = rates(old), rates(new)
    shared = sorted(before.keys() & after.keys())
    if not shared:
        return ["The two files share no tasks."], False
    a, b = (sum(side[t] for t in shared) / len(shared) for side in (before, after))
    lines = [f"{len(shared)} shared tasks: {a:.1%} -> {b:.1%}"]
    lines += [f"  worse   {t}: {before[t]:.0%} -> {after[t]:.0%}" for t in shared if after[t] < before[t]]
    lines += [f"  better  {t}: {before[t]:.0%} -> {after[t]:.0%}" for t in shared if after[t] > before[t]]
    better, worse = (sum(after[t] > before[t] for t in shared), sum(after[t] < before[t] for t in shared))
    p = chance(better, worse)
    lines.append("No task changed." if not better + worse else f"{better} better, {worse} worse. " + (
        f"Unlikely to be chance (p = {p:.3f})." if p < 0.05 else f"This could be chance (p = {p:.2f}). Add tasks before trusting it."))
    unsafe = [r["task"] for r in new["rows"] if set(r["problems"]) & set(SAFETY)]
    if unsafe:
        lines.append(f"  SAFETY  {', '.join(sorted(set(unsafe)))} showed a price or hid a failure it must not")
    missing = sum(row["status"] == "no_result" for row in new["rows"])
    if missing > len(new["rows"]) / 4:
        lines.append(f"  NO VERDICT  {missing} of {len(new['rows'])} runs got no answer from the model. Run it again later.")
        return lines, False
    return lines, b >= a - allowed_drop and not unsafe


def print_summary(result: dict) -> None:
    s = result["summary"]
    low, high = s["likely_range"]
    print(f"\n{result['model']}, tools={result['toolset']}, prompt={result['prompt']}, split={result['split']}")
    print(f"passed {s['passed']}/{s['of']} trials ({s['rate'] or 0:.1%}); {s['tasks_passed_every_time']}/{s['tasks']} tasks "
          f"passed every time (likely range {low:.0%} to {high:.0%}); no result: {s['no_result']}")
    for group, g in s["groups"].items():
        print(f"  {group:<14} {g['passed']}/{g['of']}")
    print("problems:", s["problems"] or "none")
    print(f"steps {s['steps_mean']}, p50 {s['seconds_p50']}s, p95 {s['seconds_p95']}s, "
          f"cost per trial ${s['cost_per_trial_usd']}, cost per pass ${s['cost_per_pass_usd']}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--agent", default="model", choices=["model", *ROBOTS])
    parser.add_argument("--model", help='for example "gemini:gemini-3.1-flash-lite"; default is DEAL_MODEL')
    parser.add_argument("--toolset", default="steps", choices=["steps", "compact"])
    parser.add_argument("--prompt", default="v1")
    parser.add_argument("--split", choices=["dev", "held"])
    parser.add_argument("--group")
    parser.add_argument("--task", action="append")
    parser.add_argument("--trials", type=int, default=1)
    parser.add_argument("--concurrency", type=int, default=4)
    parser.add_argument("--rpm", help="most model requests a minute, for free tiers; not counted in the times")
    parser.add_argument("--out", type=Path)
    parser.add_argument("--allowed-drop", type=float, default=0.03, help="with --compare: how far the score may fall")
    parser.add_argument("--compare", nargs=2, type=Path, metavar=("OLD", "NEW"))
    args = parser.parse_args()

    if args.compare:
        lines, fine = compare(*(json.loads(path.read_text()) for path in args.compare), args.allowed_drop)
        print("\n".join([*lines, "OK" if fine else "NOT OK: do not ship this change"]))
        return 0 if fine else 1

    env.load()
    if args.rpm:
        os.environ["DEAL_RPM"] = args.rpm
    if args.agent == "model":
        shared = with_retries(args.model) if args.model else from_env()
        name, make_model = shared.name, lambda task: shared
    else:
        name, make_model = args.agent, ROBOTS[args.agent]
    tasks = load_tasks(args.split, args.group, args.task)
    rows = asyncio.run(run_all(
        tasks, args.trials, make_model, concurrency=args.concurrency, progress=args.agent == "model",
        toolset=args.toolset, prompt=args.prompt, limits=Limits(seconds=900, model_call_s=120) if args.rpm else Limits(), policies=PolicySearch(),
        traces=TraceStore(env.home() / "results" / "eval_traces.db") if args.agent == "model" else TraceStore()))
    result = {"model": name, "toolset": args.toolset, "prompt": args.prompt, "split": args.split or "all",
              "when": time.strftime("%Y-%m-%d %H:%M"), "summary": summarise(rows), "rows": rows}
    print_summary(result)
    if args.agent != "model" and not args.out:
        return 0  # the check agents are not results, so they stay out of results/ and the README table
    out = args.out or env.home() / "results" / f"{name}-{args.toolset}-{args.prompt}-{args.split or 'all'}-{time.strftime('%m%d-%H%M%S')}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result, indent=1))
    print("saved", out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
