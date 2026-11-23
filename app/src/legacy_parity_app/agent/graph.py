"""The agent's loop as a LangGraph graph: call the model, run its tools, and repeat until it finishes.

Model calls go through our ModelClient, not LangChain's model wrappers, so record and replay sit under the whole loop.
The conversation is append-only: each assistant turn is appended exactly as it came back, thinking blocks included.
"""

import json
import operator
from collections.abc import Callable
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Annotated, Any, TypedDict

from langgraph.graph import END, START, StateGraph

from legacy_parity_app.agent.budget import Budget, OverBudget, estimate_tokens, usage_cost
from legacy_parity_app.agent.llm import ModelClient, plain
from legacy_parity_app.agent.prompts import NUDGE, SYSTEM, task_message
from legacy_parity_app.agent.settings import AgentSettings
from legacy_parity_app.agent.tools import ENDING, TOOLS, Api, ToolOutcome

USAGE_KEYS = ("input_tokens", "output_tokens", "cache_read_input_tokens", "cache_creation_input_tokens")
TOOL_NAMES = {t["name"] for t in TOOLS}


@dataclass
class RunResult:
    outcome: str
    summary: str = ""
    issues: list[dict] = field(default_factory=list)
    turns: int = 0
    calls: list[dict] = field(default_factory=list)
    usage: dict = field(default_factory=dict)
    stop: str = ""


class State(TypedDict):
    messages: Annotated[list, operator.add]
    calls: Annotated[list, operator.add]
    turns: int
    nudged: bool
    usage: dict
    pending: list  # this turn's tool_use blocks
    stop: str
    result: dict | None


def _empty_usage() -> dict:
    return dict.fromkeys(USAGE_KEYS, 0) | {"cost_usd": Decimal(0)}


def _ending(block) -> dict:
    if block.name == "ask_person":
        return {"outcome": "asked", "summary": block.input.get("question", "")}
    inputs = block.input
    return {"outcome": inputs.get("outcome", "stopped"), "summary": inputs.get("summary", ""), "issues": inputs.get("issues", [])}


def _call(api: Api, block) -> ToolOutcome:
    if block.name not in TOOL_NAMES:
        error = {"code": "UNKNOWN_TOOL", "message": f"there is no tool {block.name}", "retryable": False}
        return ToolOutcome(json.dumps({"ok": False, "error": error}), True, None, "UNKNOWN_TOOL")
    return api.call(block.name, block.input, key=block.id)


def build_graph(
    model: ModelClient,
    api: Api,
    settings: AgentSettings,
    budget: Budget,
    after_tools: Callable[[], None] | None = None,
):
    system = [{"type": "text", "text": SYSTEM, "cache_control": {"type": "ephemeral"}}]

    def request(messages: list) -> dict:
        return {
            "model": settings.model,
            "max_tokens": settings.max_tokens,
            "system": system,
            "tools": TOOLS,
            "tool_choice": {"type": "auto"},
            "thinking": {"type": "adaptive"},
            "output_config": {"effort": settings.effort},
            "messages": messages,
        }

    def call_model(state: State) -> dict:
        if state["turns"] >= settings.max_turns:
            return {"result": {"outcome": "turn_limit"}}
        params = request(state["messages"])
        prompt = plain({k: params[k] for k in ("system", "tools", "messages")})
        if estimate_tokens(prompt) > settings.max_prompt_tokens:
            return {"result": {"outcome": "prompt_limit"}}
        try:
            response = model.create(**params)
        except OverBudget as e:
            return {"result": {"outcome": "over_budget", "summary": str(e)}}
        usage = dict(state["usage"])
        for key in USAGE_KEYS:
            usage[key] += getattr(response.usage, key, None) or 0
        usage["cost_usd"] += usage_cost(settings.model, response.usage)
        update: dict[str, Any] = {"turns": state["turns"] + 1, "usage": usage, "stop": response.stop_reason or "", "pending": []}
        # Check why the model stopped before using anything it wrote.
        if response.stop_reason == "refusal":
            return update | {"result": {"outcome": "model_refused"}}
        if response.stop_reason == "max_tokens":
            return update | {"result": {"outcome": "max_tokens"}}
        messages = [{"role": "assistant", "content": response.content}]
        tool_uses = [b for b in response.content if b.type == "tool_use"]
        if tool_uses:
            return update | {"messages": messages, "pending": tool_uses}
        if state["nudged"]:
            return update | {"messages": messages, "result": {"outcome": "no_finish"}}
        return update | {"messages": messages + [{"role": "user", "content": NUDGE}], "nudged": True}

    def run_tools(state: State) -> dict:
        results, calls, ending = [], [], None
        for block in state["pending"]:
            if block.name in ENDING:
                ending = ending or _ending(block)
                continue
            outcome = _call(api, block)
            results.append({"type": "tool_result", "tool_use_id": block.id, "content": outcome.content, "is_error": outcome.is_error})
            calls.append({"name": block.name, "args": block.input, "status": outcome.status, "error_code": outcome.error_code})
        if after_tools is not None and results:
            after_tools()
        update: dict[str, Any] = {"calls": calls, "pending": []}
        if ending is not None:
            return update | {"result": ending}
        return update | {"messages": [{"role": "user", "content": results}]}

    def after_model(state: State) -> str:
        if state["result"] is not None:
            return END
        return "run_tools" if state["pending"] else "call_model"

    def after_run(state: State) -> str:
        return END if state["result"] is not None else "call_model"

    graph = StateGraph(State)
    graph.add_node("call_model", call_model)
    graph.add_node("run_tools", run_tools)
    graph.add_edge(START, "call_model")
    graph.add_conditional_edges("call_model", after_model, ["run_tools", "call_model", END])
    graph.add_conditional_edges("run_tools", after_run, ["call_model", END])
    return graph.compile()


def run_agent(
    model: ModelClient,
    api: Api,
    settings: AgentSettings,
    budget: Budget,
    brief: str,
    documents: list[tuple[str, str]],
    after_tools: Callable[[], None] | None = None,
) -> RunResult:
    graph = build_graph(model, api, settings, budget, after_tools)
    start: State = {
        "messages": [{"role": "user", "content": task_message(brief, documents)}],
        "calls": [],
        "turns": 0,
        "nudged": False,
        "usage": _empty_usage(),
        "pending": [],
        "stop": "",
        "result": None,
    }
    # Two graph steps a turn, plus a nudge and the final turn check.
    final = graph.invoke(start, {"recursion_limit": 2 * settings.max_turns + 10})
    result = final["result"] or {"outcome": "no_finish"}
    return RunResult(
        outcome=result["outcome"],
        summary=result.get("summary", ""),
        issues=result.get("issues", []),
        turns=final["turns"],
        calls=final["calls"],
        usage=final["usage"],
        stop=final["stop"],
    )
