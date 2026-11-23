"""Replay the recorded scenarios on the core and report how many match OFBiz exactly.

Exit 0: all match. 1: at least one differs. 2: the check couldn't run.

The holdout stays sealed until --open-holdout, which works once, on a clean checkout at the `core-frozen` tag. The
first holdout count is kept in the marker. Later runs report the holdout on its own line, never added to the open
count, and say whether the code that produces the result has changed since.
"""

import argparse
import hashlib
import json
import subprocess
import sys
from collections.abc import Callable
from contextlib import nullcontext
from datetime import date
from pathlib import Path

from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session, sessionmaker

from legacy_parity.core.models import database_url
from legacy_parity.core.reference import Reference, load_reference
from legacy_parity.normalize import normalize
from legacy_parity.parity.compare import differences
from legacy_parity.parity.database import NoDatabase, temporary_schema
from legacy_parity.parity.replay import replay
from legacy_parity.recordings import MARKER, load, sealed_ids
from legacy_parity.scenarios import Scenario, ScenarioError, input_hash, load_scenarios

ROOT = Path(__file__).resolve().parents[3]
CODE_ROOT = ROOT
TAG = "core-frozen"
# Everything that turns scenarios into a result. A change to any of them after opening is reported.
FROZEN = ("src/legacy_parity/**/*.py", "recordings/reference.json", "recordings/inputs.json", "uv.lock")
SessionFactory = Callable[[], Session]
Results = dict[str, list[str]]  # differences by scenario id


class CannotCheck(RuntimeError):
    pass


def main(argv: list[str] | None = None, session_factory: SessionFactory | None = None) -> int:
    parser = argparse.ArgumentParser(prog="legacy_parity.parity", description=__doc__)
    parser.add_argument("--scenarios", type=Path, default=ROOT / "scenarios")
    parser.add_argument("--recordings", type=Path, default=ROOT / "recordings")
    parser.add_argument("--out", type=Path, default=ROOT / "out")
    parser.add_argument("--open-holdout", action="store_true", help="once, at the core-frozen tag: can't be undone")
    args = parser.parse_args(argv)

    report = _report_path(args.out)
    try:
        with nullcontext() if session_factory else temporary_schema() as database:
            sessions = session_factory or sessionmaker(database)
            return _run(args, sessions, report)
    except (CannotCheck, NoDatabase) as e:
        print(e, file=sys.stderr)
    except DBAPIError as e:
        print(f"lost the database at DATABASE_URL ({database_url()}): {type(e).__name__}", file=sys.stderr)
    report.unlink(missing_ok=True)
    return 2


def code_hash(root: Path) -> str:
    """Of the files in FROZEN, with names, ignoring line endings."""
    files = sorted({path for pattern in FROZEN for path in root.glob(pattern) if path.is_file()})
    if not files:
        raise ValueError(f"no code in {root}")
    digest = hashlib.sha256()
    for path in files:
        content = path.read_bytes().replace(b"\r\n", b"\n")
        digest.update(f"{path.relative_to(root).as_posix()}\0{len(content)}\0".encode() + content)
    return digest.hexdigest()


def frozen_commit(root: Path) -> str:
    """The commit at the core-frozen tag, if the checkout is exactly that commit."""

    def git(*args: str) -> str:
        done = subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True)
        return done.stdout.strip() if done.returncode == 0 else ""

    tagged = git("rev-parse", "-q", "--verify", f"refs/tags/{TAG}^{{commit}}")
    if not tagged:
        raise CannotCheck(f"the holdout stays sealed: there is no {TAG} tag")
    if git("rev-parse", "HEAD") != tagged:
        raise CannotCheck(f"the holdout stays sealed: the checkout isn't at the {TAG} tag")
    if git("status", "--porcelain", "--untracked-files=no"):
        raise CannotCheck("the holdout stays sealed: there are uncommitted changes")
    return tagged


def _run(args: argparse.Namespace, sessions: SessionFactory, report: Path) -> int:
    scenarios, hashes, reference = _inputs(args)
    marker = args.recordings / MARKER
    if args.open_holdout and marker.exists():
        raise CannotCheck(f"the holdout is already open: {marker}")

    opened = [s for s in scenarios if not s.holdout]
    results = _compare_all(opened, _recorded(args, hashes, opened), sessions, reference)
    lines = [f"open: {_matching(results)} of {len(results)} match"]
    sections = [("Open scenarios", opened)]

    sealed = [s for s in scenarios if s.holdout]
    if args.open_holdout:
        _open(args, hashes, sealed, results, marker)
    if marker.exists():
        frozen = _marker(marker)
        holdout_results = _compare_all(
            sealed, _recorded(args, hashes, sealed, holdout=True), sessions, reference, holdout=True
        )
        count = f"holdout: {_matching(holdout_results)} of {len(holdout_results)} match"
        if "first" not in frozen:
            frozen["first"] = count
            marker.write_text(json.dumps(frozen, indent=2) + "\n", encoding="utf-8", newline="\n")
        changed = "unchanged" if code_hash(CODE_ROOT) == frozen["code"] else "changed"
        lines += [count, f"code {changed} since the holdout was opened"]
        if frozen["first"] != count:
            lines.append(f"first count: {frozen['first']}")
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
        raise CannotCheck(f"can't read the recordings in {args.recordings}: {type(e).__name__}") from None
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
    commit = frozen_commit(CODE_ROOT)
    try:
        inside = sealed_ids(args.recordings)
    except ValueError as e:
        raise CannotCheck(f"the holdout stays sealed: {e}") from None
    if wrong := [s.id for s in sealed if inside.get(s.id) != s.id]:
        raise CannotCheck(f"the holdout stays sealed: no readable sealed recording of {', '.join(wrong)}")
    _check_inputs(hashes, sealed)
    content = {"commit": commit, "tag": TAG, "code": code_hash(CODE_ROOT), "date": date.today().isoformat()}
    marker.write_text(json.dumps(content, indent=2) + "\n", encoding="utf-8", newline="\n")


def _marker(marker: Path) -> dict:
    try:
        content = json.loads(marker.read_text(encoding="utf-8"))
        content["code"]
    except (ValueError, KeyError, TypeError):
        raise CannotCheck(f"{marker} doesn't say which code was frozen") from None
    return content


def _mark_holdout_session(session: Session) -> None:
    """A hook for tests that need to tell holdout replays apart."""


def _compare_all(
    scenarios: list[Scenario],
    recorded: dict[str, list[dict]],
    sessions: SessionFactory,
    reference: Reference,
    holdout: bool = False,
) -> Results:
    results = {}
    for scenario in scenarios:
        with sessions() as session:
            try:
                if holdout:
                    _mark_holdout_session(session)
                actual = normalize(replay(scenario, session, reference))
            except DBAPIError:
                raise
            except Exception as e:
                if not holdout:
                    raise
                # The first holdout count can't be taken again: an error is a miss. Its message may hold values.
                results[scenario.id] = [f"raised {type(e).__name__}"]
                continue
            finally:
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
