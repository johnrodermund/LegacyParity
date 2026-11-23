"""A scripted model for tests: no key, no network."""

from itertools import count

from anthropic.types import Message

_ids = count()


def message(*content: dict, stop_reason: str = "end_turn", input_tokens: int = 100, output_tokens: int = 20) -> Message:
    return Message.model_validate(
        {
            "id": f"msg_{next(_ids)}",
            "type": "message",
            "role": "assistant",
            "model": "claude-haiku-5-5",
            "content": list(content),
            "stop_reason": stop_reason,
            "stop_sequence": None,
            "usage": {"input_tokens": input_tokens, "output_tokens": output_tokens},
        }
    )


def text(value: str) -> dict:
    return {"type": "text", "text": value}


def tool_use(name: str, input: dict, id: str | None = None) -> dict:
    return {"type": "tool_use", "id": id or f"toolu_{next(_ids)}", "name": name, "input": input}


def thinking(value: str = "", signature: str = "sig") -> dict:
    return {"type": "thinking", "thinking": value, "signature": signature}


def finish(outcome: str = "completed", summary: str = "done", issues: list | None = None) -> dict:
    return tool_use("finish", {"outcome": outcome, "summary": summary, "issues": issues or []})


class FakeModel:
    """Returns the scripted messages in order and keeps every request it was sent."""

    def __init__(self, *messages: Message):
        self.script = list(messages)
        self.requests: list[dict] = []

    def create(self, **params) -> Message:
        self.requests.append(params)
        if not self.script:
            raise AssertionError("the fake model ran out of scripted messages")
        return self.script.pop(0)
