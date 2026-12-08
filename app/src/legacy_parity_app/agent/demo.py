"""Run one eval task live against a running API and show each call and the order's trace.

    docker compose --profile api up -d --build --wait db api
    uv run --project app python -m legacy_parity_app.agent.demo --task t1

Live: it calls the Claude API with ANTHROPIC_API_KEY and spends money (well under a cent for one Haiku run).
"""

import argparse
import json
import os
from collections.abc import Callable
from decimal import Decimal

import httpx

from legacy_parity_app.agent.budget import Budget
from legacy_parity_app.agent.graph import run_agent
from legacy_parity_app.agent.llm import LiveClient, MissingKey, ModelClient
from legacy_parity_app.agent.settings import AgentSettings
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.trace import Tracer

from legacy_parity_app.agent.tools import Api, ToolOutcome
from legacy_parity_app.api.main_helpers import tracer_provider_from_env
from legacy_parity_app.evals.tasks import TASK

COMPOSE_AGENT_TOKEN = "agent-test-token"  # the fixed local test value in compose.yaml


class _Shown(Api):
    def __init__(self, http: httpx.Client, token: str, out: Callable[[str], None], tracer: Tracer | None = None):
        super().__init__(http, token, tracer)
        self.out = out
        self.orders: list[int] = []

    def call(self, name: str, args: dict, key: str) -> ToolOutcome:
        outcome = super().call(name, args, key)
        envelope = json.loads(outcome.content)
        self.out(f"{name} -> {outcome.status} request_id {envelope.get('request_id')} {outcome.error_code or ''}".rstrip())
        if name == "create_order" and outcome.status == 201:
            self.orders.append(envelope["data"]["id"])
        return outcome


def run_demo(model: ModelClient, http: httpx.Client, token: str, task_id: str, out: Callable[[str], None] = print,
             settings: AgentSettings | None = None, tracer: Tracer | None = None) -> int:
    settings = settings or AgentSettings.from_env()
    task = TASK[task_id]
    api = _Shown(http, token, out, tracer)
    out(f"task {task.id}: {task.title}")
    result = run_agent(model, api, settings, Budget(settings.budget_usd), task.brief, task.documents)
    out(f"outcome {result.outcome} after {result.turns} turns, cost ${result.usage.get('cost_usd', Decimal(0)):.4f}: {result.summary}")
    for issue in result.issues:
        out(f"issue {issue.get('kind')}: {issue.get('detail')}")
    for order_id in api.orders:
        trace = http.get(f"/orders/{order_id}/trace", headers={"Authorization": f"Bearer {token}"}).json()
        out("trace:\n" + json.dumps(trace.get("data"), indent=2))
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m legacy_parity_app.agent.demo")
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    parser.add_argument("--task", default="t1", choices=sorted(TASK))
    args = parser.parse_args(argv)
    settings = AgentSettings.from_env()
    token = os.environ.get("AGENT_TOKEN", COMPOSE_AGENT_TOKEN)
    try:
        with httpx.Client(base_url=args.base_url, timeout=30) as http:
            # An SDK tracer, so each tool call sends a traceparent the API's span takes as its parent. With
            # PARITY_TRACE_CONSOLE=1 the agent's spans are printed too.
            tracer = (tracer_provider_from_env() or TracerProvider()).get_tracer("legacy_parity_app.agent")
            model = LiveClient(settings, Budget(settings.budget_usd))
            return run_demo(model, http, token, args.task, settings=settings, tracer=tracer)
    except MissingKey as e:
        print(e)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
