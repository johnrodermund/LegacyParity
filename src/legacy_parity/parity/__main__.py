"""Replay the recorded scenarios on the core and report how many match OFBiz exactly.

Exit 0: all match. 1: at least one differs. 2: the check couldn't run.
"""

import argparse
import json
import sys
from collections.abc import Callable
from contextlib import nullcontext
from pathlib import Path

from sqlalchemy.orm import Session, sessionmaker

from legacy_parity.core.reference import Reference, load_reference
from legacy_parity.normalize import normalize
from legacy_parity.parity.compare import differences
from legacy_parity.parity.database import NoDatabase, temporary_schema
from legacy_parity.parity.replay import replay
from legacy_parity.recordings import load
from legacy_parity.scenarios import Scenario, ScenarioError, input_hash, load_scenarios

ROOT = Path(__file__).resolve().parents[3]
SessionFactory = Callable[[], Session]
Results = dict[str, list[str]]  # differences by scenario id


class CannotCheck(RuntimeError):
    pass


def main(argv: list[str] | None = None, session_factory: SessionFactory | None = None) -> int:
    parser = argparse.ArgumentParser(prog="legacy_parity.parity", description=__doc__)
    parser.add_argument("--scenarios", type=Path, default=ROOT / "scenarios")
    parser.add_argument("--recordings", type=Path, default=ROOT / "recordings")
    parser.add_argument("--out", type=Path, default=ROOT / "out")
    args = parser.parse_args(argv)

    report = _report_path(args.out)
    try:
        scenarios, recorded, reference = _inputs(args)
        with nullcontext(session_factory) if session_factory else temporary_schema() as database:
            sessions = session_factory or sessionmaker(database)
            results = {s.id: _compare(s, recorded[s.id], sessions, reference) for s in scenarios}
    except (CannotCheck, NoDatabase) as e:
        print(e, file=sys.stderr)
        return 2

    matching = sum(not found for found in results.values())
    lines = [f"open: {matching} of {len(results)} match", "holdout: sealed"]
    print("\n".join(lines))
    report.write_text(_markdown(lines, scenarios, results), encoding="utf-8", newline="\n")
    return 0 if matching == len(results) else 1


def _report_path(out: Path) -> Path:
    """A report from an earlier run must not pass for this one's."""
    out.mkdir(parents=True, exist_ok=True)
    (out / ".gitignore").write_text("*\n", encoding="utf-8", newline="\n")
    report = out / "report.md"
    report.unlink(missing_ok=True)
    return report


def _inputs(args: argparse.Namespace) -> tuple[list[Scenario], dict[str, list[dict]], Reference]:
    try:
        scenarios = [s for s in load_scenarios(args.scenarios) if not s.holdout]
        recorded = load(args.recordings)
        hashes = json.loads((args.recordings / "inputs.json").read_text(encoding="utf-8"))
        reference = load_reference(args.recordings / "reference.json")
    except ScenarioError as e:
        raise CannotCheck(f"scenarios: {e}") from None
    except (OSError, ValueError, KeyError) as e:
        raise CannotCheck(f"can't read the recordings in {args.recordings}: {e}") from None
    if missing := [s.id for s in scenarios if s.id not in recorded]:
        raise CannotCheck(f"no recording of {', '.join(missing)}")
    if stale := [s.id for s in scenarios if hashes.get(s.id) != input_hash(s)]:
        raise CannotCheck(f"recorded from other inputs, record again: {', '.join(stale)}")
    return scenarios, recorded, reference


def _compare(scenario: Scenario, recorded: list[dict], sessions: SessionFactory, reference: Reference) -> list[str]:
    with sessions() as session:
        actual = normalize(replay(scenario, session, reference))
        session.rollback()
    return differences(recorded, actual)


def _markdown(lines: list[str], scenarios: list[Scenario], results: Results) -> str:
    out = ["# Parity with OFBiz", "", *(f"- {line}" for line in lines), "", "| Id | Scenario | Result |", "|---|---|---|"]
    for s in scenarios:
        found = results[s.id]
        out.append(f"| {s.id} | {s.title} | {f'{len(found)} differences' if found else 'match'} |")
    for s in scenarios:
        if results[s.id]:
            out += ["", f"## {s.id} {s.title}", "", *(f"- {text}" for text in results[s.id])]
    return "\n".join(out) + "\n"


if __name__ == "__main__":
    sys.exit(main())
