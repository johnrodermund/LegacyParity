"""The model behind the agent: live, recorded, or replayed from a recording with no key.

A recording keeps, per call, a hash of the request and the whole response. Replay hands back the responses in
order and fails loudly when a request no longer matches, so a changed prompt or tool can't pass on old answers.
Before hashing, what changes on every run is taken out: the API's request ids and timestamps.
"""

import hashlib
import json
import os
import re
from pathlib import Path
from typing import Any, Protocol

import anthropic
from anthropic.types import Message

from legacy_parity_app.agent.budget import Budget, estimate_tokens
from legacy_parity_app.agent.settings import AgentSettings

TIMESTAMP = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d+)?(Z|[+-]\d{2}:\d{2})?")


class MissingKey(Exception):
    pass


class MissingRecording(Exception):
    pass


class ModelClient(Protocol):
    def create(self, **params: Any) -> Message: ...


def normalize(value: Any) -> Any:
    if isinstance(value, dict):
        if value.get("type") == "tool_result" and isinstance(value.get("content"), str):
            value = value | {"content": _normalize_json_text(value["content"])}
        return {k: normalize(v) for k, v in value.items() if k != "request_id"}
    if isinstance(value, list | tuple):
        return [normalize(v) for v in value]
    if isinstance(value, str):
        return TIMESTAMP.sub("<time>", value)
    return value


def _normalize_json_text(text: str) -> str:
    try:
        parsed = json.loads(text)
    except ValueError:
        return text
    return json.dumps(normalize(parsed), sort_keys=True)


def _plain(value: Any) -> Any:
    """SDK objects in a request (an assistant turn's content blocks) as plain data."""
    if hasattr(value, "to_dict"):
        return value.to_dict()
    if isinstance(value, dict):
        return {k: _plain(v) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [_plain(v) for v in value]
    return value


def request_hash(params: dict) -> str:
    canonical = json.dumps(normalize(_plain(params)), sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def recording_path(root: Path, model: str, task: str, safety: str) -> Path:
    return root / model / f"{task}-{safety}.json"


class LiveClient:
    def __init__(self, settings: AgentSettings, budget: Budget, client: anthropic.Anthropic | None = None):
        self.settings = settings
        self.budget = budget
        self._client = client

    def create(self, **params: Any) -> Message:
        self.budget.check(params["model"], estimate_tokens(_plain(params)), params.get("max_tokens", 0))
        try:
            response = self._sdk().messages.create(**params)
        except anthropic.AuthenticationError:
            raise MissingKey("the Claude API rejected ANTHROPIC_API_KEY") from None
        self.budget.add(params["model"], response.usage)
        return response

    def _sdk(self) -> anthropic.Anthropic:
        if self._client is None:
            if not os.environ.get("ANTHROPIC_API_KEY"):
                raise MissingKey("set ANTHROPIC_API_KEY to record or run live; replay needs no key")
            self._client = anthropic.Anthropic()
        return self._client


class RecordingClient:
    def __init__(self, inner: ModelClient, path: Path):
        self.inner = inner
        self.path = path
        self.calls: list[dict] = []
        self.model: str | None = None

    def create(self, **params: Any) -> Message:
        response = self.inner.create(**params)
        self.model = params.get("model", self.model)
        self.calls.append({"request_hash": request_hash(params), "response": response.to_dict()})
        return response

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        data = {"model": self.model, "calls": self.calls}
        self.path.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8", newline="\n")


class ReplayClient:
    def __init__(self, path: Path):
        self.path = path
        self.used = 0
        self._calls: list[dict] | None = None

    def create(self, **params: Any) -> Message:
        calls = self._load()
        index = self.used
        if index >= len(calls):
            raise MissingRecording(f"{self.path}: call {index} was never recorded (the recording has {len(calls)})")
        if calls[index]["request_hash"] != request_hash(params):
            raise MissingRecording(f"{self.path}: call {index} differs from the recording (request hash changed)")
        self.used += 1
        return Message.model_validate(calls[index]["response"])

    def finished(self) -> bool:
        return self.used == len(self._load())

    def _load(self) -> list[dict]:
        if self._calls is None:
            if not self.path.exists():
                raise MissingRecording(f"no recording at {self.path}: record it with --mode record")
            self._calls = json.loads(self.path.read_text(encoding="utf-8"))["calls"]
        return self._calls
