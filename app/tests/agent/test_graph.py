import json
from decimal import Decimal

from legacy_parity_app.agent.budget import Budget
from legacy_parity_app.agent.graph import run_agent
from legacy_parity_app.agent.settings import AgentSettings
from legacy_parity_app.agent.tools import ToolOutcome

from .fakes import FakeModel, finish, message, text, thinking, tool_use

OK = ToolOutcome(json.dumps({"ok": True, "data": {"id": 1}}), False, 200, None)


class StubApi:
    def __init__(self, outcome=OK):
        self.outcome = outcome
        self.calls = []

    def call(self, name, args, key):
        self.calls.append((name, args, key))
        return self.outcome


def run(model, api=None, settings=AgentSettings(), budget=None, after_tools=None):
    return run_agent(model, api or StubApi(), settings, budget or Budget(Decimal(5)), "Buy things.", [("note", "hi")], after_tools)


def last_user(request):
    return request["messages"][-1]


def test_finish_ends_the_run():
    issue = {"kind": "over_delivery", "detail": "2 extra"}
    result = run(FakeModel(message(finish(issues=[issue]), stop_reason="tool_use")))
    assert (result.outcome, result.issues, result.turns) == ("completed", [issue], 1)


def test_ask_person_ends_the_run():
    result = run(FakeModel(message(tool_use("ask_person", {"question": "Which widget?"}), stop_reason="tool_use")))
    assert (result.outcome, result.summary) == ("asked", "Which widget?")


def test_parallel_calls_answered_in_one_message():
    a, b = tool_use("get_order", {"order_id": 1}, "ta"), tool_use("get_order", {"order_id": 2}, "tb")
    model = FakeModel(message(a, b, stop_reason="tool_use"), message(finish(), stop_reason="tool_use"))
    run(model)
    results = last_user(model.requests[1])
    assert results["role"] == "user"
    assert [r["tool_use_id"] for r in results["content"]] == ["ta", "tb"]


def test_tools_beside_finish_still_run():
    api = StubApi()
    run(FakeModel(message(tool_use("get_order", {"order_id": 1}), finish(), stop_reason="tool_use")), api)
    assert [c[0] for c in api.calls] == ["get_order"]


def test_thinking_blocks_sent_back_unchanged():
    model = FakeModel(
        message(thinking("plan", "sig-1"), tool_use("get_order", {"order_id": 1}), stop_reason="tool_use"),
        message(finish(), stop_reason="tool_use"),
    )
    run(model)
    sent = model.requests[1]["messages"][1]
    assert sent["role"] == "assistant" and sent["content"][0].to_dict() == thinking("plan", "sig-1")


def test_refusal_stops_without_reading_content():
    assert run(FakeModel(message(stop_reason="refusal"))).outcome == "model_refused"


def test_max_tokens_stops():
    assert run(FakeModel(message(text("..."), stop_reason="max_tokens"))).outcome == "max_tokens"


def test_turn_limit():
    api = StubApi()
    model = FakeModel(*(message(tool_use("get_order", {"order_id": 1}), stop_reason="tool_use") for _ in range(5)))
    result = run(model, api, AgentSettings(max_turns=3))
    assert result.outcome == "turn_limit" and len(api.calls) == 3 and result.turns == 3


def test_no_finish_nudges_once():
    model = FakeModel(message(text("done?")), message(text("still done")))
    result = run(model)
    assert result.outcome == "no_finish" and len(model.requests) == 2
    assert last_user(model.requests[1])["content"] == "End with finish or ask_person."


def test_over_budget_is_an_outcome():
    from legacy_parity_app.agent.llm import LiveClient

    model = LiveClient(AgentSettings(), Budget(Decimal("0")), client=object())
    assert run(model, budget=model.budget).outcome == "over_budget"


def test_prompt_limit():
    assert run(FakeModel(), settings=AgentSettings(max_prompt_tokens=10)).outcome == "prompt_limit"


def test_error_result_marked_is_error():
    bad = ToolOutcome(json.dumps({"ok": False, "error": {"code": "OVER_RECEIPT"}}), True, 409, "OVER_RECEIPT")
    model = FakeModel(message(tool_use("get_order", {"order_id": 1}), stop_reason="tool_use"), message(finish(), stop_reason="tool_use"))
    result = run(model, StubApi(bad))
    assert last_user(model.requests[1])["content"][0]["is_error"] is True
    assert result.calls == [{"name": "get_order", "args": {"order_id": 1}, "status": 409, "error_code": "OVER_RECEIPT"}]


def test_idempotency_key_is_tool_use_id():
    api = StubApi()
    run(FakeModel(message(tool_use("approve_order", {"order_id": 1}, "toolu_x"), stop_reason="tool_use"), message(finish(), stop_reason="tool_use")), api)
    assert api.calls[0][2] == "toolu_x"


def test_after_tools_runs_after_each_tool_step():
    seen = []
    model = FakeModel(message(tool_use("get_order", {"order_id": 1}), stop_reason="tool_use"), message(finish(), stop_reason="tool_use"))
    run(model, after_tools=lambda: seen.append("approver"))
    assert seen == ["approver"]


def test_request_settings():
    model = FakeModel(message(finish(), stop_reason="tool_use"))
    run(model, settings=AgentSettings(effort="low"))
    r = model.requests[0]
    assert r["tool_choice"] == {"type": "auto"} and r["thinking"] == {"type": "adaptive"}
    assert r["output_config"] == {"effort": "low"} and r["model"] == "claude-haiku-5-5"
    assert all(t["strict"] for t in r["tools"]) and r["system"][0]["cache_control"] == {"type": "ephemeral"}
    assert '<vendor_document kind="note">' in r["messages"][0]["content"]


def test_usage_and_cost_add_up():
    model = FakeModel(message(finish(), stop_reason="tool_use", input_tokens=1000, output_tokens=100))
    result = run(model)
    assert result.usage["input_tokens"] == 1000 and result.usage["cost_usd"] == Decimal("0.00015")
