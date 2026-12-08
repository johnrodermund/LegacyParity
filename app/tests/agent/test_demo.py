import json

import httpx

from opentelemetry.sdk.trace import TracerProvider

from legacy_parity_app.agent.demo import run_demo
from legacy_parity_app.api.main_helpers import tracer_provider_from_env

from ..api.conftest import AGENT, make_client
from ..conftest import empty
from .fakes import FakeModel, finish, message, tool_use


def test_demo_prints_each_call_and_the_trace(engine, reference):
    empty(engine)
    lines = []
    model = FakeModel(
        message(tool_use("create_order", {"lines": [{"product": "GZ-1000", "quantity": "10", "unit_price": "20.00"}]}), stop_reason="tool_use"),
        message(finish(), stop_reason="tool_use"),
    )
    with make_client(engine, reference) as http:
        code = run_demo(model, http, AGENT, "t1", out=lines.append)
    empty(engine)
    text = "\n".join(lines)
    assert code == 0 and "create_order -> 201" in text and "request_id" in text
    trace = json.loads(text.split("trace:\n", 1)[1])
    assert [r["path"] for r in trace["requests"]] == ["/orders"]


def test_console_traces_only_when_asked(monkeypatch):
    monkeypatch.delenv("PARITY_TRACE_CONSOLE", raising=False)
    assert tracer_provider_from_env() is None
    monkeypatch.setenv("PARITY_TRACE_CONSOLE", "1")
    assert isinstance(tracer_provider_from_env(), TracerProvider)


def test_demo_sends_traceparent(monkeypatch):
    seen = []

    def handler(request):
        seen.append(request.headers.get("traceparent"))
        return httpx.Response(201, json={"ok": True, "data": {"id": 1}, "request_id": "r"})

    model = FakeModel(
        message(tool_use("create_order", {"lines": []}), stop_reason="tool_use"),
        message(finish(), stop_reason="tool_use"),
    )
    http = httpx.Client(transport=httpx.MockTransport(handler), base_url="http://x")
    run_demo(model, http, "t", "t1", out=lambda line: None, tracer=TracerProvider().get_tracer("demo"))
    assert seen[0] and seen[0].startswith("00-")
