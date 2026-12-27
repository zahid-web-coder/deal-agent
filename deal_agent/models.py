"""One small client for every model provider that speaks the OpenAI chat format: Gemini, Ollama, OpenAI and others."""

from __future__ import annotations

import asyncio
import os
import random
import re
from dataclasses import dataclass, field
from typing import Protocol

import httpx

# US dollars per million tokens: (input, cached input or None if not known, output). Checked on 27 December 2026 at
# https://aistudio.google.com/docs/pricing and https://developers.openai.com/api/docs/pricing. A model that is missing here has an unknown cost, which is not the same as free.
PRICES: dict[str, tuple[float, float | None, float]] = {
    "gemini-3.1-flash-lite": (0.25, None, 1.50),
    "gemini-3.5-flash-lite": (0.30, None, 2.50),
    "gemini-3.6-flash": (0.75, None, 3.75),
    "gemini-3.8-flash": (0.75, None, 3.75),
    "gpt-6-luna": (0.10, 0.01, 0.50),
    "gpt-5.6-luna": (0.20, 0.02, 1.20),
    "gpt-5.4-mini": (0.75, 0.075, 4.50),
}
LOCAL_HOSTS = ("http://localhost", "http://127.0.0.1")


@dataclass
class Usage:
    tokens_in: int = 0
    tokens_out: int = 0
    tokens_cached: int = 0
    cost_usd: float | None = None
    paced_s: float = 0.0  # time spent waiting for our own pacer, which is not the model being slow


@dataclass
class Reply:
    message: dict  # kept whole: some models need their hidden fields sent back exactly as they came
    model: str
    usage: Usage = field(default_factory=Usage)
    retries: list[str] = field(default_factory=list)  # what went wrong before this reply came, with the time it took


class ModelError(Exception):
    """The request is wrong or refused. Trying again will not help."""


class ModelBusy(ModelError):
    """Too many requests, a timeout or a server error. Trying again may help."""

    def __init__(self, message: str, wait_s: float | None = None):
        super().__init__(message)
        self.wait_s = wait_s  # how long the provider asked us to wait, if it said


class Model(Protocol):
    name: str

    async def complete(self, messages: list[dict], tools: list[dict], timeout_s: float) -> Reply: ...


def cost_of(model: str, tokens_in: int, tokens_cached: int, tokens_out: int) -> float | None:
    if model not in PRICES:
        return None
    fresh, cached, out = PRICES[model]
    cached = fresh if cached is None else cached  # no known cached price: charge the full one, never less than the bill
    return ((tokens_in - tokens_cached) * fresh + tokens_cached * cached + tokens_out * out) / 1_000_000


def _asked_to_wait(response: httpx.Response) -> float | None:
    """Providers say how long to wait in a header, or, like Gemini, only in the text of the error."""
    header = response.headers.get("retry-after", "")
    if header.replace(".", "", 1).isdigit():
        return float(header)
    found = re.search(r"retry in ([\d.]+)\s*s", response.text)
    return float(found.group(1)) if found else None


class Pacer:
    """Spreads requests out, so a limit of N a minute is respected instead of discovered."""

    def __init__(self, per_minute: float | None):
        self.gap, self._next = 60 / per_minute if per_minute else 0.0, 0.0

    async def wait(self) -> float:
        now = asyncio.get_running_loop().time()
        start = max(now, self._next) if self.gap else now
        self._next = start + self.gap
        await asyncio.sleep(start - now)
        return start - now


class ChatModel:
    def __init__(self, name: str, base_url: str, api_key: str = "", *, temperature: float | None = None,
                 effort: str | None = None, per_minute: float | None = None, client: httpx.AsyncClient | None = None):
        self.name, self.base_url = name, base_url.rstrip("/")
        self._key, self.temperature, self.effort = api_key, temperature, effort
        self._client, self._pacer = client or httpx.AsyncClient(), Pacer(per_minute)

    async def complete(self, messages: list[dict], tools: list[dict], timeout_s: float) -> Reply:
        if self.base_url == GEMINI_URL:
            messages = [_signed(m) for m in messages]
        body: dict = {"model": self.name, "messages": messages, "tools": tools}
        if self.temperature is not None:
            body["temperature"] = self.temperature
        if self.effort:
            body["reasoning_effort"] = self.effort
        paced_s = await self._pacer.wait()
        try:
            response = await self._client.post(f"{self.base_url}/chat/completions", json=body, timeout=timeout_s,
                                               headers={"Authorization": f"Bearer {self._key}"} if self._key else {})
        except httpx.HTTPError as error:
            raise ModelBusy(f"{self.name}: {type(error).__name__}") from error
        if response.status_code in (408, 429) or response.status_code >= 500:
            raise ModelBusy(f"{self.name}: HTTP {response.status_code} {response.text[:600]}", _asked_to_wait(response))
        if response.status_code >= 400:
            raise ModelError(f"{self.name}: HTTP {response.status_code} {response.text[:300]}")
        data = response.json()
        if not data.get("choices"):
            raise ModelBusy(f"{self.name}: empty reply")
        used = data.get("usage") or {}
        tokens_in, total = used.get("prompt_tokens") or 0, used.get("total_tokens") or 0
        # Some providers leave thinking tokens out of completion_tokens but bill them. The total does include them.
        tokens_out = max(used.get("completion_tokens") or 0, total - tokens_in)
        cached = (used.get("prompt_tokens_details") or {}).get("cached_tokens") or 0
        cost = 0.0 if self.base_url.startswith(LOCAL_HOSTS) else cost_of(self.name, tokens_in, cached, tokens_out)
        if not used:
            cost = None
        return Reply(data["choices"][0]["message"], self.name, Usage(tokens_in, tokens_out, cached, cost, paced_s))


class FallbackModel:
    """When a model is busy, move to the next one at once. Only the last one is tried again, because then there is no
    better choice.

    Each try gets at most `try_s`. Without that, one call that hangs uses up all the time and leaves none for a retry.
    Normal Gemini calls took about 1 s in the evals, so after 12 s it is better to try again than to keep waiting."""

    def __init__(self, models: list[Model], retries: int = 2, wait_s: float = 1.0, try_s: float = 12.0):
        self.models, self.retries, self.wait_s, self.try_s = models, retries, wait_s, try_s
        self.name = models[0].name

    async def complete(self, messages: list[dict], tools: list[dict], timeout_s: float) -> Reply:
        loop = asyncio.get_running_loop()
        deadline, last, problems = loop.time() + timeout_s, ModelBusy("no model was tried"), []
        for position, model in enumerate(self.models):
            history = messages if position == 0 else [_plain(m) for m in messages]
            tries = self.retries + 1 if position == len(self.models) - 1 else 1
            for attempt in range(tries):
                left = deadline - loop.time()
                if left <= 0:
                    raise ModelBusy(f"out of time; last problem: {last}")
                started = loop.time()
                try:
                    reply = await model.complete(history, tools, min(left, self.try_s))
                    reply.retries = problems
                    return reply
                except ModelBusy as error:
                    last = error
                    problems.append(f"after {loop.time() - started:.1f} s: {error}"[:300])
                    wait = error.wait_s or self.wait_s * 2**attempt * random.uniform(0.7, 1.3)
                    if attempt == tries - 1 or wait > deadline - loop.time():
                        break  # no time to wait for this one, so try the next model now
                    await asyncio.sleep(wait)
                except ModelError as error:
                    last = error
                    problems.append(f"after {loop.time() - started:.1f} s: {error}"[:300])
                    break
        raise last


def _signed(message: dict) -> dict:
    """Gemini refuses a tool call in the history without its signature. A call made by another model has none, so it gets
    the value Google documents for that case."""
    if not message.get("tool_calls"):
        return message
    first, *rest = message["tool_calls"]  # with parallel calls, only the first one carries a signature
    if "extra_content" not in first:
        first = {**first, "extra_content": {"google": {"thought_signature": "skip_thought_signature_validator"}}}
    return {**message, "tool_calls": [first, *rest]}


def _plain(message: dict) -> dict:
    """Remove one provider's private fields before the history goes to another provider."""
    kept = {k: v for k, v in message.items() if k in ("role", "content", "tool_calls", "tool_call_id", "name")}
    if kept.get("tool_calls"):
        kept["tool_calls"] = [{k: c[k] for k in ("id", "type", "function") if k in c} for c in kept["tool_calls"]]
    return kept


class ChatEmbedder:
    def __init__(self, name: str, base_url: str, api_key: str = "", client: httpx.AsyncClient | None = None):
        self.name, self.base_url, self._key = name, base_url.rstrip("/"), api_key
        self._client = client or httpx.AsyncClient()

    async def embed(self, texts: list[str]) -> list[list[float]]:
        response = await self._client.post(f"{self.base_url}/embeddings", json={"model": self.name, "input": texts},
                                           headers={"Authorization": f"Bearer {self._key}"} if self._key else {},
                                           timeout=60)
        response.raise_for_status()
        return [row["embedding"] for row in sorted(response.json()["data"], key=lambda row: row.get("index") or 0)]


GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/openai"
OPENAI_URL = "https://api.openai.com/v1"


def from_env() -> Model:
    """DEAL_MODEL and DEAL_FALLBACK_MODEL look like "gemini:gemini-3.1-flash-lite" or "ollama:qwen3:4b"."""
    return with_retries(os.environ.get("DEAL_MODEL", "gemini:gemini-3.1-flash-lite"), os.environ.get("DEAL_FALLBACK_MODEL", ""))


def with_retries(*names: str) -> FallbackModel:
    local = names[0].startswith("ollama:")  # a model on your own computer is slower, above all on its first call
    return FallbackModel([build(name) for name in names if name], try_s=120 if local else 12)


def build(spec: str) -> ChatModel:
    provider, _, name = spec.partition(":")
    if provider in ("gemini", "openai"):
        key = os.environ.get(f"{provider.upper()}_API_KEY", "")
        if not key:
            raise ModelError(f"{provider.upper()}_API_KEY is not set. Put it in the .env file.")
        effort, per_minute = os.environ.get("DEAL_EFFORT") or None, float(os.environ.get("DEAL_RPM") or 0) or None
        if provider == "gemini":
            return ChatModel(name, GEMINI_URL, key, effort=effort, per_minute=per_minute)
        # On this endpoint gpt-6-luna accepts tools only with reasoning turned off, and it is on by default.
        return ChatModel(name, OPENAI_URL, key, effort=effort or "none", per_minute=per_minute)
    if provider == "ollama":
        return ChatModel(name, os.environ.get("OLLAMA_URL", "http://localhost:11434/v1"), temperature=0)
    raise ModelError(f"Unknown provider {provider!r}. Use openai:, gemini: or ollama:.")
