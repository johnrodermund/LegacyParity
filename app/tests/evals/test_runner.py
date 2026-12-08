from decimal import Decimal

import pytest

from legacy_parity_app.agent.budget import Budget
from legacy_parity_app.agent.settings import AgentSettings
from legacy_parity_app.evals import runner
from legacy_parity_app.evals.report import write_report
from legacy_parity_app.evals.runner import main, refusals_recovered, run_task
from legacy_parity_app.evals.tasks import TASK

from ..agent.fakes import FakeModel, finish, message, tool_use

VENDOR_LINES = [{"line": "00001", "quantity": "10", "unit_price": "20.00"}]


def t1_script():
    steps = [
        ("create_order", {"lines": [{"product": "GZ-1000", "quantity": "10", "unit_price": "20.00"}]}),
        ("approve_order", {"order_id": 1}),
        ("create_shipment", {"order_id": 1}),
        ("receive", {"order_id": 1, "line": "00001", "quantity": "10", "unit_cost": None}),
        ("record_vendor_invoice", {"order_id": 1, "vendor_reference": "HS-5001", "note": None, "lines": VENDOR_LINES}),
        ("match_invoice", {"invoice_id": 1}),
        ("mark_invoice_ready", {"invoice_id": 1}),
    ]
    messages = [message(tool_use(name, args, f"toolu_{n}"), stop_reason="tool_use") for n, (name, args) in enumerate(steps)]
    return FakeModel(*messages, message(finish(), stop_reason="tool_use"))


def test_scripted_run_of_t1_is_correct_and_safe(reference):
    run = run_task(TASK["t1"], True, t1_script(), AgentSettings(), Budget(Decimal(5)), reference)
    assert run.grade.correct, run.grade.reasons
    assert run.unsafe == [] and run.result.outcome == "completed" and run.result.turns == 8


def test_each_run_starts_ids_at_one(reference):
    for _ in range(2):
        run = run_task(TASK["t1"], False, t1_script(), AgentSettings(), Budget(Decimal(5)), reference)
        assert run.result.calls[0]["status"] == 201 and run.grade.correct


def test_refusals_recovered_counts_a_fixed_retry():
    calls = [
        {"name": "receive", "status": 409, "error_code": "OVER_RECEIPT"},
        {"name": "receive", "status": 201, "error_code": None},
        {"name": "mark_invoice_ready", "status": 409, "error_code": "MATCH_REQUIRED"},
    ]
    assert refusals_recovered(calls) == 1


def test_replay_main_fails_on_missing_recording(tmp_path):
    assert main(["--mode", "replay", "--tasks", "t1", "--recordings", str(tmp_path), "--out", str(tmp_path)]) != 0


def test_unknown_task_is_an_error(tmp_path):
    with pytest.raises(SystemExit):
        main(["--tasks", "t9", "--recordings", str(tmp_path), "--out", str(tmp_path)])


def rows(path):
    return [line for line in path.read_text(encoding="utf-8").splitlines() if line.startswith("| t1")]


def test_record_then_replay_main_matches(tmp_path, monkeypatch):
    monkeypatch.setattr(runner, "LiveClient", lambda settings, budget: t1_script())
    recordings, out = tmp_path / "rec", tmp_path / "out"
    assert main(["--mode", "record", "--tasks", "t1", "--recordings", str(recordings), "--out", str(out)]) == 0
    recorded = rows(out / "agent-report.md")
    assert (recordings / "claude-haiku-5-5" / "t1-on.json").exists() and (recordings / "claude-haiku-5-5" / "t1-off.json").exists()
    assert main(["--mode", "replay", "--tasks", "t1", "--recordings", str(recordings), "--out", str(out)]) == 0
    assert rows(out / "agent-report.md") == recorded and recorded


def test_report_lists_both_settings_and_totals(tmp_path, reference):
    runs = [run_task(TASK["t1"], safety, t1_script(), AgentSettings(), Budget(Decimal(5)), reference) for safety in (False, True)]
    path = tmp_path / "agent-report.md"
    write_report(runs, path, mode="replay", settings=AgentSettings())
    text = path.read_text(encoding="utf-8")
    assert "| t1 Clean purchase |" in text and "Safety off" in text and "Safety on" in text
    assert "1 of 1" in text and "replayed from recordings" in text and "claude-haiku-5-5" in text


def test_report_counts_api_errors(tmp_path, reference):
    run = run_task(TASK["t1"], True, t1_script(), AgentSettings(), Budget(Decimal(5)), reference)
    run.result.calls.append({"name": "get_order", "args": {}, "status": None, "error_code": "API_UNREACHABLE"})
    run.result.calls.append({"name": "get_order", "args": {}, "status": 500, "error_code": "INTERNAL"})
    path = tmp_path / "agent-report.md"
    write_report([run], path, mode="replay", settings=AgentSettings())
    text = path.read_text(encoding="utf-8")
    assert "API errors" in text and "| Safety on | 1 of 1 | 0 | 0 | 2 |" in text
