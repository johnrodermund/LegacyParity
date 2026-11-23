"""Record the purchase scenarios from OFBiz in Docker.

Prints counts and ids, never results: five scenarios are holdout.
"""

import argparse
import json
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Callable
from datetime import date
from pathlib import Path

from legacy_parity.recordings import RecordingError, check, write
from legacy_parity.scenarios import Scenario, ScenarioError, load_scenarios, to_recorder_json

ROOT = Path(__file__).resolve().parents[2]
COMMIT = "ed7d8095d378beb8f81285f69e8890bb8bc1fd74"
IMAGE = "legacyparity-ofbiz:ed7d8095"
PASSES = 3

Runner = Callable[[list[str], Path], int]


def run_command(command: list[str], log: Path) -> int:
    with log.open("wb") as f:
        return subprocess.run(command, stdout=f, stderr=subprocess.STDOUT).returncode


def main(argv: list[str] | None = None, runner: Runner = run_command) -> int:
    args = _parse(argv)
    try:
        scenarios = load_scenarios(args.scenarios)
        if args.only:
            scenarios = _only(scenarios, [i.strip().zfill(2) for i in args.only.split(",")])  # PowerShell sends 01,06 as 1,6
        if args.passes < 1:
            raise ScenarioError("--passes must be at least 1")
        if not args.no_write and (args.only or args.passes < PASSES):
            raise ScenarioError(f"--only, or fewer than {PASSES} passes, needs --no-write")
    except ScenarioError as e:
        print(e, file=sys.stderr)
        return 2

    args.build_dir.mkdir(parents=True, exist_ok=True)
    # The folder holds raw results, holdout ones included, so it ignores itself wherever the repository is cloned.
    (args.build_dir / ".gitignore").write_text("*\n", encoding="utf-8", newline="\n")
    if left := sorted(args.build_dir.glob("record-*")):
        print("an earlier run was killed, or is still running, and left holdout results. If none is running, delete:")
        for path in left:
            print(path)
        return 1
    if not _image_ready(args.build_dir, runner):
        return 1
    work = Path(tempfile.mkdtemp(prefix="only-" if args.only else "record-", dir=args.build_dir))
    try:
        code = _record(scenarios, args, work, runner)
    except RecordingError as e:
        print(e)
        code = 1
    finally:
        if args.only:
            print(f"raw results kept in {work}")
            deleted = True
        else:
            deleted = _delete(work)
    return code if deleted else 1


def _parse(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="legacy_parity.record", description=__doc__)
    parser.add_argument("--only", help="comma-separated scenario ids, not holdout; keeps the raw results")
    parser.add_argument("--passes", type=int, default=PASSES)
    parser.add_argument("--no-write", action="store_true", help="check, but leave the recordings alone")
    parser.add_argument("--scenarios", type=Path, default=ROOT / "scenarios")
    parser.add_argument("--recordings", type=Path, default=ROOT / "recordings")
    parser.add_argument("--build-dir", type=Path, default=ROOT / "build")
    return parser.parse_args(argv)


def _only(scenarios: list[Scenario], ids: list[str]) -> list[Scenario]:
    chosen = [s for s in scenarios if s.id in ids]
    if unknown := set(ids) - {s.id for s in chosen}:
        raise ScenarioError(f"--only: no scenario {', '.join(sorted(unknown))}")
    if holdout := [s.id for s in chosen if s.holdout]:
        raise ScenarioError(f"--only: {', '.join(holdout)} is holdout, and --only keeps raw results")
    return chosen


def _image_ready(build_dir: Path, runner: Runner) -> bool:
    log = build_dir / "image.log"
    if runner(["docker", "image", "inspect", IMAGE], log) != 0:
        print(f"building {IMAGE}, about 11 minutes")
        if runner(["docker", "build", "-t", IMAGE, str(ROOT / "recorder")], log) != 0:
            print(f"image build failed, see {log}")
            return False
    log.unlink(missing_ok=True)
    return True


def _record(scenarios: list[Scenario], args: argparse.Namespace, work: Path, runner: Runner) -> int:
    passes, references, failed = [], [], []
    for n in range(1, args.passes + 1):
        print(f"pass {n} of {args.passes}", flush=True)
        io = work / f"pass-{n}"
        io.mkdir()
        # Every second pass runs in reverse, so a scenario that depends on the ones before it shows.
        text = to_recorder_json(scenarios, reverse=n % 2 == 0)
        (io / "scenarios.json").write_text(text, encoding="utf-8", newline="\n")
        command = [
            "docker", "run", "--rm", "--memory", "4g", "--network", "none",
            "-v", f"{ROOT / 'recorder'}:/recorder:ro", "-v", f"{io.resolve()}:/io",
            IMAGE, "bash", "/recorder/run.sh",
        ]  # fmt: skip
        if (code := runner(command, io / "run.log")) != 0:
            failed.append(f"pass {n}: container exited {code}")
        passes.append(_events(io / "raw.jsonl"))
        references.append(_reference(io / "reference.json"))

    result = check(scenarios, passes)
    if args.passes == 1:
        print(f"{len(result.stable)} captured, {len(result.missing)} missing")
    else:
        print(f"{len(result.stable)} stable, {len(result.unstable)} unstable, {len(result.missing)} missing")
    for name, ids in (("unstable", result.unstable), ("missing", result.missing)):
        if ids:
            print(f"{name}: {', '.join(ids)}")
    if None in references:
        failed.append("reference.json is missing")
    elif any(r != references[0] for r in references):
        failed.append("reference.json differs between passes")
    for problem in failed:
        print(problem)

    if not failed and not args.no_write:
        header = {
            "ofbizCommit": COMMIT,
            "demoData": "OFBiz demo data, gradle loadAll, H2",
            "user": "system",
            "passes": args.passes,
            "date": date.today().isoformat(),
        }
        write(args.recordings, scenarios, result, header)
        text = json.dumps(references[0], indent=2, sort_keys=True) + "\n"
        (args.recordings / "reference.json").write_text(text, encoding="utf-8", newline="\n")
    return 1 if failed or result.unstable or result.missing else 0


def _delete(work: Path) -> bool:
    try:
        shutil.rmtree(work)
    except OSError as e:
        print(f"couldn't delete {work}, which holds holdout results: delete it by hand ({type(e).__name__})")
        return False
    return True


def _reference(path: Path) -> dict | None:
    """The recorded settings, or None if the container died before writing them whole."""
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        return None


def _events(path: Path) -> list[dict]:
    lines = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
    events = []
    for i, line in enumerate(lines):
        try:
            events.append(json.loads(line))
        except json.JSONDecodeError:
            # A container that dies mid-write leaves half a line; its scenario is then missing.
            if i != len(lines) - 1:
                raise RecordingError(f"line {i + 1} of {path.name} isn't JSON") from None
    return events


if __name__ == "__main__":
    sys.exit(main())
