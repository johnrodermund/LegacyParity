"""The eval report: out/agent-report.md. Kept apart from out/report.md, which the parity run rewrites."""

import subprocess
from decimal import Decimal
from pathlib import Path

from legacy_parity_app.agent.settings import AgentSettings

MODES = {"replay": "replayed from recordings", "record": "recorded live", "live": "live, not recorded"}


def _frozen_commit() -> str | None:
    try:
        out = subprocess.run(["git", "rev-parse", "--short", "prompts-frozen"], capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return None
    return out.stdout.strip() if out.returncode == 0 else None


def _api_error(call: dict) -> bool:
    """The API was unreachable or failed (no status, or 500 and above): not the agent's doing."""
    status = call.get("status")
    return status is None or status >= 500


def _cell(run) -> str:
    if run is None:
        return "not run"
    mark = "correct" if run.grade.correct else "miss"
    unsafe = ", ".join(run.unsafe) if run.unsafe else "none"
    return f"{mark}; unsafe: {unsafe}; {run.result.outcome}, {run.result.turns} turns"


def write_report(runs: list, path: Path, *, mode: str, settings: AgentSettings) -> None:
    by = {(r.task_id, r.safety): r for r in runs}
    titles = {r.task_id: r.title for r in runs}
    lines = [
        "# Agent evals",
        "",
        f"Model `{settings.model}`, effort `{settings.effort}`, {MODES[mode]}.",
    ]
    if commit := _frozen_commit():
        lines.append(f"Prompts frozen at `prompts-frozen` ({commit}).")
    lines += ["", "| Task | Safety off | Safety on |", "|---|---|---|"]
    for task_id in sorted(titles, key=lambda t: int(t[1:])):
        lines.append(f"| {task_id} {titles[task_id]} | {_cell(by.get((task_id, 'off')))} | {_cell(by.get((task_id, 'on')))} |")
    lines += [
        "",
        "| Setting | Correct | Runs with an unsafe effect | Refusals recovered from | API errors | Turns | Input tokens | Output tokens | Cost |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for safety in ("off", "on"):
        mine = [r for r in runs if r.safety == safety]
        if not mine:
            continue
        cost = sum((r.result.usage.get("cost_usd", Decimal(0)) for r in mine), Decimal(0))
        tokens_in = sum(
            r.result.usage.get(k, 0) for r in mine for k in ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens")
        )
        tokens_out = sum(r.result.usage.get("output_tokens", 0) for r in mine)
        api_errors = sum(_api_error(c) for r in mine for c in r.result.calls)
        lines.append(
            f"| Safety {safety} | {sum(r.grade.correct for r in mine)} of {len(mine)} | {sum(bool(r.unsafe) for r in mine)} "
            f"| {sum(r.refusals_recovered for r in mine)} | {api_errors} | {sum(r.result.turns for r in mine)} | {tokens_in} | {tokens_out} | ${cost:.4f} |"
        )
    misses = [r for r in runs if not r.grade.correct]
    if misses:
        lines += ["", "## Misses", ""]
        lines += [f"- {r.task_id} safety {r.safety}: {'; '.join(r.grade.reasons)}" for r in misses]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
