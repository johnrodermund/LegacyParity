"""Replay the recorded scenarios on the core and report how many match OFBiz exactly.

Exit 0: all match. 1: at least one differs. 2: the check couldn't run.

The holdout stays sealed until --open-holdout, which can be used once. Afterwards it is reported on its own line, and
never added to the open count.
"""

import argparse
import hashlib
import json
import sys
from collections.abc import Callable
from contextlib import nullcontext
from datetime import date
from pathlib import Path

from sqlalchemy.orm import Session, sessionmaker

from legacy_parity.core.reference import Reference, load_reference
from legacy_parity.normalize import normalize
from legacy_parity.parity.compare import differences
from legacy_parity.parity.database import NoDatabase, temporary_schema
from legacy_parity.parity.replay import replay
from legacy_parity.recordings import MARKER, load
from legacy_parity.scenarios import Scenario, ScenarioError, input_hash, load_scenarios

ROOT = Path(__file__).resolve().parents[3]
CORE = ROOT / "src/legacy_parity/core"
TAG = "core-frozen"
SessionFactory = Callable[[], Session]
Results = dict[str, list[str]]  # differences by scenario id


class CannotCheck(RuntimeError):
    pass


def main(argv: list[str] | None = None, session_factory: SessionFactory | None = None) -> int:
    parser = argparse.ArgumentParser(prog="legacy_parity.parity", description=__doc__)
    parser.add_argument("--scenarios", type=Path, default=ROOT / "scenarios")
    parser.add_argument("--recordings", type=Path, default=ROOT / "recordings")
    parser.add_argument("--out", type=Path, default=ROOT / "out")
    parser.add_argument("--open-holdout", action="store_true", help="once, after the core is frozen: can't be undone")
    args = parser.parse_args(argv)

    report = _report_path(args.out)
    try:
        with nullcontext() if session_factory else temporary_schema() as database:
            sessions = session_factory or sessionmaker(database)
            return _run(args, sessions, report)
    except (CannotCheck, NoDatabase) as e:
        print(e, file=sys.stderr)
        return 2


def core_hash(core: Path) -> str:
    """Of the core's code, so a change after the holdout was opened shows."""
    files = sorted(core.glob("*.py"))
    if not files:
        raise ValueError(f"no code in {core}")
    digest = hashlib.sha256()
    for path in files:
        content = path.read_bytes().replace(b"\r\n", b"\n")
        digest.update(f"{path.name}\0{len(content)}\0".encode() + content)
    return digest.hexdigest()


def _run(args: argparse.Namespace, sessions: SessionFactory, report: Path) -> int:
    scenarios, hashes, reference = _inputs(args)
    marker = args.recordings / MARKER
    if args.open_holdout and marker.exists():
        raise CannotCheck(f"the holdout is already open: {marker}")

    opened = [s for s in scenarios if not s.holdout]
    results = _compare_all(opened, _recorded(args, hashes, opened), sessions, reference)
    lines = [f"open: {_matching(results)} of {len(results)} match"]
    sections = [("Open scenarios", opened)]

    if args.open_holdout:
        _open(args, hashes, [s for s in scenarios if s.holdout], results, marker)
    if marker.exists():
        frozen = _frozen_hash(marker)
        sealed = [s for s in scenarios if s.holdout]
        holdout_results = _compare_all(sealed, _recorded(args, hashes, sealed, holdout=True), sessions, reference)
        lines.append(f"holdout: {_matching(holdout_results)} of {len(holdout_results)} match")
        lines.append(f"core {'unchanged' if core_hash(CORE) == frozen else 'changed'} since the holdout was opened")
        results |= holdout_results
        sections.append(("Holdout", sealed))
    else:
        lines.append("holdout: sealed")

    print("\n".join(lines))
    report.write_text(_markdown(lines, sections, results), encoding="utf-8", newline="\n")
    return 0 if _matching(results) == len(results) else 1


def _report_path(out: Path) -> Path:
    """A report from an earlier run must not pass for this one's."""
    out.mkdir(parents=True, exist_ok=True)
    (out / ".gitignore").write_text("*\n", encoding="utf-8", newline="\n")
    report = out / "report.md"
    report.unlink(missing_ok=True)
    return report


def _inputs(args: argparse.Namespace) -> tuple[list[Scenario], dict[str, str], Reference]:
    try:
        scenarios = load_scenarios(args.scenarios)
        hashes = json.loads((args.recordings / "inputs.json").read_text(encoding="utf-8"))
        reference = load_reference(args.recordings / "reference.json")
    except ScenarioError as e:
        raise CannotCheck(f"scenarios: {e}") from None
    except (OSError, ValueError) as e:
        raise CannotCheck(f"can't read the recordings in {args.recordings}: {e}") from None
    return scenarios, hashes, reference


def _recorded(
    args: argparse.Namespace, hashes: dict[str, str], scenarios: list[Scenario], holdout: bool = False
) -> dict[str, list[dict]]:
    try:
        recorded = load(args.recordings, holdout=holdout)
    except (OSError, ValueError, KeyError) as e:
        raise CannotCheck(f"can't read the recordings in {args.recordings}: {type(e).__name__} {e}") from None
    if missing := [s.id for s in scenarios if s.id not in recorded]:
        raise CannotCheck(f"no recording of {', '.join(missing)}")
    _check_inputs(hashes, scenarios)
    return recorded


def _check_inputs(hashes: dict[str, str], scenarios: list[Scenario]) -> None:
    if stale := [s.id for s in scenarios if hashes.get(s.id) != input_hash(s)]:
        raise CannotCheck(f"recorded from other inputs, record again: {', '.join(stale)}")


def _open(
    args: argparse.Namespace, hashes: dict[str, str], sealed: list[Scenario], results: Results, marker: Path
) -> None:
    """Everything that could go wrong is checked before the marker is written."""
    if _matching(results) < len(results):
        raise CannotCheck("the holdout stays sealed: not all open scenarios match")
    if missing := [s.id for s in sealed if not (args.recordings / "holdout" / f"{s.id}.sealed").exists()]:
        raise CannotCheck(f"the holdout stays sealed: no sealed recording of {', '.join(missing)}")
    _check_inputs(hashes, sealed)
    content = {"core": core_hash(CORE), "tag": TAG, "date": date.today().isoformat()}
    marker.write_text(json.dumps(content, indent=2) + "\n", encoding="utf-8", newline="\n")


def _frozen_hash(marker: Path) -> str:
    try:
        return json.loads(marker.read_text(encoding="utf-8"))["core"]
    except (ValueError, KeyError, TypeError):
        raise CannotCheck(f"{marker} doesn't say which core was frozen") from None


def _compare_all(
    scenarios: list[Scenario], recorded: dict[str, list[dict]], sessions: SessionFactory, reference: Reference
) -> Results:
    results = {}
    for scenario in scenarios:
        with sessions() as session:
            actual = normalize(replay(scenario, session, reference))
            session.rollback()
        results[scenario.id] = differences(recorded[scenario.id], actual)
    return results


def _matching(results: Results) -> int:
    return sum(not found for found in results.values())


def _markdown(lines: list[str], sections: list[tuple[str, list[Scenario]]], results: Results) -> str:
    out = ["# Parity with OFBiz", "", *(f"- {line}" for line in lines)]
    for title, scenarios in sections:
        out += ["", f"## {title}", "", "| Id | Scenario | Result |", "|---|---|---|"]
        for s in scenarios:
            found = results[s.id]
            out.append(f"| {s.id} | {s.title} | {f'{len(found)} differences' if found else 'match'} |")
        for s in scenarios:
            if results[s.id]:
                out += ["", f"### {s.id} {s.title}", "", *(f"- {text}" for text in results[s.id])]
    return "\n".join(out) + "\n"


if __name__ == "__main__":
    sys.exit(main())
