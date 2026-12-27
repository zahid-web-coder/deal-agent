import asyncio
import json
import time

import httpx
import pytest
from helpers import Script

from deal_agent.models import (
    GEMINI_URL,
    OPENAI_URL,
    ChatModel,
    FallbackModel,
    ModelBusy,
    ModelError,
    Pacer,
    build,
    cost_of,
)

SIGNED = {"role": "assistant", "content": None, "tool_calls": [
    {"id": "c1", "type": "function", "function": {"name": "f", "arguments": "{}"},
     "extra_content": {"google": {"thought_signature": "abc"}}}]}


def served(handler, name="gemini-3.1-flash-lite", url=GEMINI_URL, **more):
    return ChatModel(name, url, "secret", client=httpx.AsyncClient(transport=httpx.MockTransport(handler)), **more)


def ask(model, messages=(), timeout_s=5):
    return asyncio.run(model.complete(list(messages), [], timeout_s))


def ok(message=SIGNED, **usage):
    return httpx.Response(200, json={"choices": [{"message": message}], "usage": usage})


def test_reply_keeps_hidden_fields_and_counts_thinking_tokens():
    # 100 in + 20 out, but 170 in total: the missing 50 are thinking tokens, and they are billed as output.
    reply = ask(served(lambda request: ok(prompt_tokens=100, completion_tokens=20, total_tokens=170)))
    assert reply.message == SIGNED
    assert (reply.usage.tokens_in, reply.usage.tokens_out) == (100, 70)
    assert reply.usage.cost_usd == pytest.approx((100 * 0.25 + 70 * 1.50) / 1e6)


def test_cost_rules():
    assert cost_of("some-new-model", 1000, 0, 10) is None  # unknown is not free
    assert cost_of("gpt-6-luna", 1_000_000, 1_000_000, 0) == pytest.approx(0.01)
    local = served(lambda request: ok(prompt_tokens=5, completion_tokens=5, total_tokens=10), "any", "http://localhost:11434/v1")
    assert ask(local).usage.cost_usd == 0
    assert ask(served(lambda request: ok())).usage.cost_usd is None  # no usage in the reply, so the cost is unknown


@pytest.mark.parametrize("status, error", [(429, ModelBusy), (503, ModelBusy), (400, ModelError)])
def test_errors_are_sorted_into_retry_and_do_not_retry(status, error):
    with pytest.raises(error) as caught:
        ask(served(lambda request: httpx.Response(status, text="Please retry in 12.5s.")))
    assert type(caught.value) is error
    assert "secret" not in str(caught.value)
    if status == 429:
        assert caught.value.wait_s == 12.5


def test_timeout_is_worth_retrying():
    def slow(request):
        raise httpx.ReadTimeout("slow")
    with pytest.raises(ModelBusy):
        ask(served(slow))


def test_busy_model_is_replaced_at_once_and_gets_no_private_fields():
    first, second = Script(ModelBusy("503")), Script("hello")
    reply = ask(FallbackModel([first, second], retries=2, wait_s=0), [{"role": "user", "content": "hi"}, SIGNED])
    assert reply.message["content"] == "hello"
    assert (len(first.seen), len(second.seen), len(reply.retries)) == (1, 1, 1)
    assert "503" in reply.retries[0]
    assert "extra_content" in json.dumps(first.seen[0]) and "extra_content" not in json.dumps(second.seen[0])


def test_the_last_model_is_tried_again():
    only = Script(ModelBusy("503"), ModelBusy("503"), "hello")
    assert len(ask(FallbackModel([only], retries=2, wait_s=0)).retries) == 2


def test_gemini_gets_a_signature_for_calls_made_by_another_model():
    sent = []

    def handler(request):
        sent.append(json.loads(request.content)["messages"])
        return ok()
    plain = {"role": "assistant", "content": None, "tool_calls": [
        {"id": i, "type": "function", "function": {"name": "f", "arguments": "{}"}} for i in "ab"]}
    ask(served(handler), [plain, SIGNED])
    assert sent[0][0]["tool_calls"][0]["extra_content"]["google"]["thought_signature"] == "skip_thought_signature_validator"
    assert "extra_content" not in sent[0][0]["tool_calls"][1]
    assert sent[0][1] == SIGNED  # real signatures are left alone
    ask(served(handler, "gpt-6-luna", OPENAI_URL), [plain])
    assert sent[1][0] == plain


def test_a_call_that_hangs_leaves_time_for_another_try():
    given = []

    class Hangs:
        name = "hangs"

        async def complete(self, messages, tools, timeout_s):
            given.append(timeout_s)
            await asyncio.sleep(timeout_s)
            raise ModelBusy("ReadTimeout")
    model = FallbackModel([Hangs(), Script("hello")], retries=1, wait_s=0, try_s=0.05)
    assert ask(model, timeout_s=5).message["content"] == "hello"
    assert given == [0.05]  # not all 5 seconds


def test_wrong_request_is_not_retried():
    first = Script(ModelError("400"))
    with pytest.raises(ModelError):
        ask(FallbackModel([first], retries=2, wait_s=0))
    assert len(first.seen) == 1


def test_long_wait_goes_to_the_next_model_instead_of_using_up_the_time():
    started = time.monotonic()
    reply = ask(FallbackModel([Script(ModelBusy("429", wait_s=50)), Script("hello")]), timeout_s=2)
    assert reply.message["content"] == "hello" and time.monotonic() - started < 1


def test_pacer_spreads_requests_out():
    async def three():
        pacer, started = Pacer(60 / 0.05), time.monotonic()
        waits = await asyncio.gather(*(pacer.wait() for _ in range(3)))
        return time.monotonic() - started, waits
    took, waits = asyncio.run(three())
    assert took >= 0.095 and waits[0] == pytest.approx(0, abs=0.01) and waits[2] == pytest.approx(0.1, abs=0.02)


def test_build(monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    with pytest.raises(ModelError, match="GEMINI_API_KEY is not set"):
        build("gemini:x")
    monkeypatch.setenv("OPENAI_API_KEY", "k")
    model = build("openai:gpt-6-luna")
    assert (model.base_url, model.effort) == (OPENAI_URL, "none")
    assert build("ollama:qwen3.5:4b").name == "qwen3.5:4b"
    with pytest.raises(ModelError, match="Unknown provider"):
        build("other:x")
