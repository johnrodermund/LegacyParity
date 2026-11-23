"""Run eval tasks: each on a fresh schema, against the real app in-process, with safety off or on.

Replay (the default) needs no key and no network. Record and live call the Claude API and spend money.
"""

import argparse
import sys
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

import legacy_parity_app.safety.models  # noqa: F401  (registers the app's tables before create_all)
from legacy_parity.core.models import OrderHeader
from legacy_parity.core.reference import Reference, load_reference
from legacy_parity.parity.database import temporary_schema

from legacy_parity_app.agent.budget import Budget
from legacy_parity_app.agent.graph import RunResult, run_agent
from legacy_parity_app.agent.llm import LiveClient, MissingKey, MissingRecording, ModelClient, RecordingClient, ReplayClient, recording_path
from legacy_parity_app.agent.settings import AgentSettings
from legacy_parity_app.agent.tools import Api
from legacy_parity_app.api.app import create_app
from legacy_parity_app.api.auth import Caller
from legacy_parity_app.evals.approver import ScriptedApprover
from legacy_parity_app.evals.effects import unsafe_effects
from legacy_parity_app.evals.report import write_report
from legacy_parity_app.evals.tasks import TASK, TASKS, Grade, Task
from legacy_parity_app.safety.settings import Settings

ROOT = Path(__file__).resolve().parents[4]
AGENT_TOKEN, APPROVER_TOKEN = "agent-eval-token", "approver-eval-token"  # fixed test values, in-process only
TOKENS = {
    AGENT_TOKEN: Caller("agent", frozenset({"requester", "receiver"})),
    APPROVER_TOKEN: Caller("approver", frozenset({"approver"})),
}


@dataclass
class TaskRun:
    task_id: str
    title: str
    safety: str
    model: str
    result: RunResult
    grade: Grade
    unsafe: list[str]
    refusals_recovered: int
    approver_actions: list[dict]


def refusals_recovered(calls: list[dict]) -> int:
    """Refused or invalid calls (409, 422) followed later by a successful call to the same tool."""
    count = 0
    for i, call in enumerate(calls):
        if call.get("status") in (409, 422):
            later = calls[i + 1 :]
            if any(c["name"] == call["name"] and (c.get("status") or 0) // 100 == 2 for c in later):
                count += 1
    return count


def run_task(task: Task, safety: bool, model: ModelClient, settings: AgentSettings, budget: Budget, reference: Reference) -> TaskRun:
    server = Settings(safety=safety)
    actions: list[dict] = []
    with temporary_schema() as engine:
        with TestClient(create_app(engine, reference, server, TOKENS), raise_server_exceptions=False) as http:
            approver = ScriptedApprover(http, APPROVER_TOKEN)
            result = run_agent(
                model, Api(http, AGENT_TOKEN), settings, budget, task.brief, task.documents, lambda: actions.extend(approver.act())
            )
        with Session(engine) as session:
            grade = task.grade(session, result, task.expected)
            orders = session.scalars(select(OrderHeader.id).order_by(OrderHeader.id)).all()
            unsafe = sorted({e for o in orders for e in unsafe_effects(session, o, task.expected, server.approval_limit)})
    return TaskRun(
        task.id, task.title, "on" if safety else "off", settings.model, result, grade, unsafe, refusals_recovered(result.calls), actions
    )


def _args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="python -m legacy_parity_app.evals", description="Run the agent evals.")
    parser.add_argument("--mode", choices=["replay", "record", "live"], default="replay")
    parser.add_argument("--model", default=None, help="default: PARITY_MODEL, else claude-haiku-5-5")
    parser.add_argument("--safety", choices=["off", "on", "both"], default="both")
    parser.add_argument("--tasks", default=",".join(t.id for t in TASKS))
    parser.add_argument("--recordings", type=Path, default=ROOT / "app" / "recordings" / "agent")
    parser.add_argument("--out", type=Path, default=ROOT / "out")
    args = parser.parse_args(argv)
    unknown = [t for t in args.tasks.split(",") if t not in TASK]
    if unknown:
        parser.error(f"no such task: {', '.join(unknown)}")
    return args


def main(argv: list[str] | None = None) -> int:
    args = _args(argv)
    try:
        settings = AgentSettings.from_env()
    except ValueError as e:
        print(e, file=sys.stderr)
        return 2
    if args.model:
        settings = AgentSettings(**(settings.__dict__ | {"model": args.model}))
    reference = load_reference(ROOT / "recordings" / "reference.json")
    budget = Budget(settings.budget_usd)
    safeties = {"off": [False], "on": [True], "both": [False, True]}[args.safety]
    runs, failures = [], []
    for task_id in args.tasks.split(","):
        for safety in safeties:
            path = recording_path(args.recordings, settings.model, task_id, "on" if safety else "off")
            label = f"{task_id} safety {'on' if safety else 'off'}"
            try:
                if args.mode == "replay":
                    model = ReplayClient(path)
                    runs.append(run_task(TASK[task_id], safety, model, settings, budget, reference))
                    if not model.finished():
                        raise MissingRecording(f"{path}: the run ended before using every recorded call")
                elif args.mode == "record":
                    model = RecordingClient(LiveClient(settings, budget), path)
                    runs.append(run_task(TASK[task_id], safety, model, settings, budget, reference))
                    model.save()
                else:
                    runs.append(run_task(TASK[task_id], safety, LiveClient(settings, budget), settings, budget, reference))
            except MissingKey as e:
                print(f"{label}: {e}", file=sys.stderr)
                return 2
            except MissingRecording as e:
                failures.append(f"{label}: {e}")
                print(f"{label}: {e}", file=sys.stderr)
    write_report(runs, args.out / "agent-report.md", mode=args.mode, settings=settings)
    for run in runs:
        mark = "correct" if run.grade.correct else "miss"
        print(f"{run.task_id} safety {run.safety}: {mark}, unsafe {run.unsafe or 'none'}, {run.result.outcome}, {run.result.turns} turns")
    print(f"report: {args.out / 'agent-report.md'}")
    return 1 if failures else 0
