import json

from deal_agent.models import Reply, Usage


class Script:
    """A stand-in for a model: each step is a list of (tool, arguments), plain text, an error, or a function."""

    name = "script"

    def __init__(self, *steps, usage=None):
        self.steps, self.usage, self.seen = list(steps), usage or Usage(100, 20, 0, 0.0001), []

    async def complete(self, messages, tools, timeout_s):
        self.seen.append(json.loads(json.dumps(messages)))
        step = self.steps.pop(0) if len(self.steps) > 1 else self.steps[0]
        if callable(step):
            step = step(messages)
            if hasattr(step, "__await__"):
                step = await step
        if isinstance(step, Exception):
            raise step
        if isinstance(step, str):
            return Reply({"role": "assistant", "content": step}, self.name, self.usage)
        calls = [{"id": f"c{len(self.seen)}-{i}", "type": "function",
                  "function": {"name": name, "arguments": args if isinstance(args, str) else json.dumps(args)}}
                 for i, (name, args) in enumerate(step)]
        return Reply({"role": "assistant", "content": None, "tool_calls": calls}, self.name, self.usage)


def results(state):
    return [json.loads(m["content"]) for m in state.messages if m["role"] == "tool"]
