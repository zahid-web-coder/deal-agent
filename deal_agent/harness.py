"""The code around the model: run the tools it asks for, keep the history, apply the limits, and never trust the end.

The model decides what to do next. This file decides whether it may, for how long, and whether the answer can go out.
"""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from .models import Model, ModelError
from .pricing import Shopper
from .state import RunState
from .tools import Toolbox, amounts_in, build_answer, size_not_given
from .tracing import TraceStore

PROMPTS = Path(__file__).parent / "prompts"


@dataclass(frozen=True)
class Limits:
    steps: int = 12
    tool_calls: int = 40
    seconds: float = 90
    model_call_s: float = 45
    cost_usd: float = 0.05
    same_call: int = 3  # the same tool with the same inputs this many times means the agent is stuck
    rejected_answers: int = 3
    plain_replies: int = 2


class Agent:
    def __init__(self, model: Model, toolbox: Toolbox | None = None, *, traces: TraceStore | None = None,
                 limits: Limits | None = None, prompt: str = "v2", source: str = "app",
                 on_event: Callable[[dict], None] = lambda event: None):
        self.model, self.toolbox = model, toolbox or Toolbox()
        self.traces, self.limits = traces or TraceStore(), limits or Limits()
        self.prompt, self.source = (PROMPTS / f"{prompt}.md").read_text().strip(), source
        self.on_event = on_event  # told about every step as it happens, so a page can show progress

    async def run(self, request: str, shopper: Shopper | None = None) -> RunState:
        state = RunState(request=request, shopper=shopper or Shopper())
        cards = ", ".join(f"{c.bank} {c.card_type} card" for c in state.shopper.cards) or "none"
        new_to = ", ".join(state.shopper.new_to) or "none"
        state.messages = [
            {"role": "system", "content": self.prompt},
            {"role": "user", "content": f"{request}\n\n[Shopper profile. Cards: {cards}. Never ordered from: {new_to}.]"},
        ]
        return await self._loop(state)

    async def reply(self, run_id: str, text: str) -> RunState:
        """Carry on after the agent asked the shopper something."""
        state = self.traces.load(run_id)
        if state is None or state.status != "needs_input":
            raise ValueError("That run is not waiting for a reply.")
        state.messages.append({"role": "user", "content": text})
        state.request += f"\n{text}"
        state.status, state.answer = "running", None
        return await self._loop(state)

    async def resume(self, run_id: str) -> RunState:
        """Carry on after a crash, from the last finished step. Tools only read, so doing one twice is harmless."""
        state = self.traces.load(run_id)
        if state is None or state.status != "running":
            raise ValueError("That run is not in progress.")
        return await self._loop(state)

    async def _loop(self, state: RunState) -> RunState:
        self.traces.save(state, self.source)
        while state.status == "running":
            if reason := self._over_limit(state):
                self._stop(state, reason)
                self.traces.save(state, self.source)
                break
            started = time.perf_counter()
            state.step += 1
            try:
                left = self.limits.seconds - state.active_s
                async with asyncio.timeout(left):
                    await self._step(state, min(self.limits.model_call_s, left))
            except TimeoutError:
                self._stop(state, "time limit")
            except asyncio.CancelledError:
                self._stop(state, "shopper left")  # they closed the page, so nobody is waiting for the answer
                raise
            except ModelError as error:
                self._stop(state, f"model problem: {error}")
            finally:
                state.active_s += time.perf_counter() - started
                self.traces.save(state, self.source)
        return state

    def _over_limit(self, state: RunState) -> str | None:
        limits = self.limits
        checks = {
            "step limit": state.step >= limits.steps,
            "tool call limit": state.tool_calls >= limits.tool_calls,
            "time limit": state.active_s >= limits.seconds,
            "cost limit": state.cost_usd >= limits.cost_usd,
            "stuck repeating one call": max(state.calls_made.values(), default=0) >= limits.same_call,
            "answer rejected too often": state.rejected_answers >= limits.rejected_answers,
            "no answer submitted": state.plain_replies >= limits.plain_replies,
        }
        return next((reason for reason, hit in checks.items() if hit), None)

    async def _step(self, state: RunState, timeout_s: float) -> None:
        self.on_event({"type": "thinking", "step": state.step})
        with self.traces.span(state.run_id, state.step, "model", self.model.name, {"messages": len(state.messages)}) as span:
            reply = await self.model.complete(state.messages, self.toolbox.specs(), timeout_s)
            usage = reply.usage
            span.name, span.output, span.cost_usd = reply.model, reply.message, usage.cost_usd
            span.not_counted_s, span.retries = usage.paced_s, reply.retries
            span.tokens_in, span.tokens_out, span.tokens_cached = usage.tokens_in, usage.tokens_out, usage.tokens_cached
        state.active_s -= usage.paced_s
        state.tokens_in += usage.tokens_in
        state.tokens_out += usage.tokens_out
        state.cost_usd += usage.cost_usd or 0.0
        state.cost_known = state.cost_known and usage.cost_usd is not None

        calls = reply.message.get("tool_calls") or []
        if not calls:
            state.plain_replies += 1
            state.messages += [{"role": "assistant", "content": reply.message.get("content") or ""},
                               {"role": "user", "content": "[System] Nothing was sent to the shopper. Use a tool. To "
                                                           "finish, call submit_answer."}]
            return
        # Look-ups run together. Tools that end the run go last, so an answer can use what this step just found.
        ends = [c for c in calls if self._ends_run(c)]
        lookups = [c for c in calls if not self._ends_run(c)]
        room = max(self.limits.tool_calls - state.tool_calls, 0)  # a model can ask for any number of tools in one step
        results = {id(c): json.dumps({"error": "Skipped. Too many tool calls in this run."}) for c in lookups[room:]}
        answers = await asyncio.gather(*(self._call(state, c) for c in lookups[:room]))
        results.update(zip(map(id, lookups[:room]), answers))
        for call in ends:
            results[id(call)] = (await self._call(state, call) if state.status == "running"
                                 else json.dumps({"error": "Skipped. The run has already ended."}))
        # History is added in one go, so a crash can never leave a tool call without its result.
        state.messages += [reply.message] + [
            {"role": "tool", "tool_call_id": call["id"], "content": results[id(call)]} for call in calls]

    def _ends_run(self, call: dict) -> bool:
        tool = self.toolbox.tools.get(call["function"]["name"])
        return bool(tool and tool.ends_run)

    async def _call(self, state: RunState, call: dict) -> str:
        name, raw = call["function"]["name"], call["function"].get("arguments") or "{}"
        lookup = not self._ends_run(call)
        state.tool_calls += 1
        key = f"{name} {_canonical(raw)}"
        if lookup:  # answers have their own limit, and a question ends the step anyway
            state.calls_made[key] = state.calls_made.get(key, 0) + 1
        self.on_event({"type": "tool_start", "step": state.step, "name": name, "args": raw})
        with self.traces.span(state.run_id, state.step, "tool", name, raw) as span:
            if lookup and key in state.call_results:
                span.outcome = "repeated"
                text = json.dumps({"note": "You already made this exact call. Use this result or try something else.",
                                   "result": json.loads(state.call_results[key])})
            else:
                result, span.outcome = await self.toolbox.call(state, name, raw)
                text = json.dumps(result)
                if lookup:
                    state.amounts_seen = sorted(set(state.amounts_seen) | amounts_in(result))
                    if span.outcome == "ok":
                        state.call_results[key] = text
                elif result.get("accepted") is False:
                    span.outcome = "rejected"
            span.output = text
        self.on_event({"type": "tool_end", "step": state.step, "name": name, "outcome": span.outcome,
                       "result": json.loads(text)})
        return text

    def _stop(self, state: RunState, reason: str) -> None:
        """End safely: give the best price already proven, or say plainly that there is no answer."""
        state.status, state.stop_reason = "stopped", reason
        safe = [key for key, q in state.quotes.items() if not size_not_given(state, q)]
        if safe:
            quote_id = state.chosen_quote or min(safe, key=lambda key: state.quotes[key]["final_price"])
            text = "I could not finish checking. This is the lowest price I had confirmed, so please check that it fits."
            state.answer = build_answer(state, "deal", text, quote_id, []) | {"complete": False}
        else:
            state.answer = {"kind": "failed", "complete": False, "notes": [],
                            "message": "Sorry, I could not finish this. Please try again."}


def _canonical(raw: str) -> str:
    try:
        return json.dumps(json.loads(raw), sort_keys=True)
    except json.JSONDecodeError:
        return raw
