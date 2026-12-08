import json
from decimal import Decimal

import pytest

from legacy_parity_app.agent.budget import Budget
from legacy_parity_app.agent.llm import (
    LiveClient,
    MissingKey,
    MissingRecording,
    RecordingClient,
    ReplayClient,
    recording_path,
    request_hash,
)
from legacy_parity_app.agent.settings import AgentSettings

from .fakes import FakeModel, message, text

PARAMS = {"model": "claude-haiku-5-5", "system": "a", "messages": [{"role": "user", "content": "hi"}]}


def record(tmp_path, *params):
    path = tmp_path / "run.json"
    recorder = RecordingClient(FakeModel(*(message(text(f"reply {i}")) for i in range(len(params)))), path)
    replies = [recorder.create(**p) for p in params]
    recorder.save()
    return path, replies


def test_record_then_replay_returns_same_messages(tmp_path):
    second = PARAMS | {"messages": PARAMS["messages"] + [{"role": "assistant", "content": "x"}]}
    path, replies = record(tmp_path, PARAMS, second)
    replay = ReplayClient(path)
    assert [replay.create(**PARAMS).to_dict(), replay.create(**second).to_dict()] == [r.to_dict() for r in replies]
    assert replay.finished()


def test_replay_fails_loudly_when_request_changes(tmp_path):
    path, _ = record(tmp_path, PARAMS)
    with pytest.raises(MissingRecording, match="call 0.*hash"):
        ReplayClient(path).create(**(PARAMS | {"system": "b"}))


def test_replay_fails_loudly_without_file(tmp_path):
    with pytest.raises(MissingRecording, match="no recording"):
        ReplayClient(tmp_path / "x.json").create(**PARAMS)


def test_replay_fails_when_calls_run_out(tmp_path):
    path, _ = record(tmp_path, PARAMS)
    replay = ReplayClient(path)
    replay.create(**PARAMS)
    with pytest.raises(MissingRecording, match="call 1"):
        replay.create(**PARAMS)


def test_unused_calls_mean_not_finished(tmp_path):
    path, _ = record(tmp_path, PARAMS, PARAMS)
    replay = ReplayClient(path)
    replay.create(**PARAMS)
    assert not replay.finished()


def test_same_run_twice_hashes_the_same():
    def run(request_id, at):
        envelope = {"ok": True, "request_id": request_id, "data": {"at": at, "id": 1}}
        result = {"type": "tool_result", "tool_use_id": "t1", "content": json.dumps(envelope)}
        return {"messages": [{"role": "user", "content": [result]}]}

    assert request_hash(run("r-1", "2026-11-23T10:00:00Z")) == request_hash(run("r-2", "2026-11-24T11:12:13.5+00:00"))


def test_hash_sees_real_changes():
    assert request_hash(PARAMS) != request_hash(PARAMS | {"system": "b"})


def test_live_client_without_key_names_the_variable(monkeypatch, tmp_path):
    for name in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_PROFILE"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.setenv("ANTHROPIC_CONFIG_DIR", str(tmp_path))
    with pytest.raises(MissingKey, match="ANTHROPIC_API_KEY"):
        LiveClient(AgentSettings(), Budget(Decimal(5))).create(**PARAMS, max_tokens=10)


def test_recording_has_no_headers_or_key(tmp_path, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test-not-real")
    path, _ = record(tmp_path, PARAMS)
    saved = path.read_text(encoding="utf-8")
    assert "sk-test" not in saved and "x-api-key" not in saved.lower() and "authorization" not in saved.lower()


def test_recording_path():
    assert recording_path(__import__("pathlib").Path("r"), "claude-haiku-5-5", "t1", "on").as_posix() == "r/claude-haiku-5-5/t1-on.json"
