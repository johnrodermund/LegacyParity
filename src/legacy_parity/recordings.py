"""Keep the scenarios whose passes agree, and store them.

Holdout scenarios are sealed: compressed and encoded so nobody reads their
results by accident before the core is frozen. It isn't security.
"""

import base64
import gzip
import json
from dataclasses import dataclass
from pathlib import Path

from legacy_parity.normalize import normalize
from legacy_parity.scenarios import Scenario, input_hash

MARKER = "HOLDOUT_OPENED"


class HoldoutSealed(RuntimeError):
    pass


class RecordingError(ValueError):
    """Messages hold ids and field names, never recorded values: they may be holdout results."""


@dataclass(frozen=True)
class Result:
    stable: dict[str, list[dict]]
    unstable: list[str]
    missing: list[str]


def check(scenarios: list[Scenario], passes: list[list[dict]]) -> Result:
    """Compare raw events from each pass, scenario by scenario."""
    if not passes:
        raise RecordingError("no passes to compare")
    known = {s.id for s in scenarios}
    for events in passes:
        if unknown := {e["scenario"] for e in events} - known:
            raise RecordingError(f"events of unknown scenarios: {', '.join(sorted(unknown))}")

    result = Result(stable={}, unstable=[], missing=[])
    for s in scenarios:
        captures = [[e for e in events if e["scenario"] == s.id] for events in passes]
        if not all(_complete(s, capture) for capture in captures):
            result.missing.append(s.id)
            continue
        first, *others = [_normalize(s.id, capture) for capture in captures]
        if all(steps == first for steps in others):
            result.stable[s.id] = first
        else:
            result.unstable.append(s.id)
    return result


def write(root: Path, scenarios: list[Scenario], result: Result, header: dict) -> None:
    """Write the stable scenarios, and delete the files of those that aren't."""
    opened, sealed = root / "ofbiz", root / "holdout"
    written = set()
    for directory in (opened, sealed):
        directory.mkdir(parents=True, exist_ok=True)
    for s in scenarios:
        if s.id not in result.stable:
            continue
        content = {"header": header, "scenario": s.id, "title": s.title, "steps": result.stable[s.id]}
        text = json.dumps(content, indent=2, sort_keys=True) + "\n"
        if s.holdout:
            path = sealed / f"{s.id}.sealed"
            # A fixed time, so the same results give the same file.
            text = base64.b64encode(gzip.compress(text.encode(), mtime=0)).decode() + "\n"
        else:
            path = opened / f"{s.id}.json"
        path.write_text(text, encoding="utf-8", newline="\n")
        written.add(path)
    inputs = {s.id: input_hash(s) for s in scenarios if s.id in result.stable}
    text = json.dumps(inputs, indent=2, sort_keys=True) + "\n"
    (root / "inputs.json").write_text(text, encoding="utf-8", newline="\n")
    for path in (*opened.glob("*.json"), *sealed.glob("*.sealed")):
        if path not in written:
            path.unlink()


def load(root: Path, holdout: bool = False) -> dict[str, list[dict]]:
    """Return steps by scenario id: the open scenarios, or only the holdout ones."""
    if not holdout:
        texts = [p.read_text(encoding="utf-8") for p in sorted((root / "ofbiz").glob("*.json"))]
    elif (root / MARKER).exists():
        texts = [gzip.decompress(base64.b64decode(p.read_bytes())) for p in sorted((root / "holdout").glob("*.sealed"))]
    else:
        raise HoldoutSealed(f"{root / MARKER} doesn't exist: the holdout stays sealed until the core is frozen")
    contents = [json.loads(text) for text in texts]
    return {c["scenario"]: c["steps"] for c in contents}


def sealed_ids(root: Path) -> dict[str, str]:
    """Scenario id inside each sealed file, by file name, without returning anything else. Unreadable: ValueError."""
    ids = {}
    for path in sorted((root / "holdout").glob("*.sealed")):
        try:
            ids[path.stem] = json.loads(gzip.decompress(base64.b64decode(path.read_bytes(), validate=False)))["scenario"]
        except (ValueError, OSError, KeyError, TypeError, EOFError):
            raise ValueError(f"{path.name} can't be read") from None
    return ids


def _complete(s: Scenario, events: list[dict]) -> bool:
    return [(e["index"], e["action"]) for e in events] == [(i, a.do) for i, a in enumerate(s.actions)]


def _normalize(scenario_id: str, events: list[dict]) -> list[dict]:
    try:
        return normalize(events)
    except KeyError as e:
        raise RecordingError(f"scenario {scenario_id}: missing field {e}") from None
    except (TypeError, ArithmeticError) as e:
        raise RecordingError(f"scenario {scenario_id}: can't normalize ({type(e).__name__})") from None
