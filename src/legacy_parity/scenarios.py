"""Load purchase scenarios from YAML and export them for the recorder.

Every problem is a ScenarioError naming the file and the field, so a typo stops
the run before Docker starts instead of being recorded as an OFBiz result.
"""

import hashlib
import json
import re
from collections.abc import Callable
from dataclasses import asdict, dataclass
from pathlib import Path

import yaml

DECIMAL = re.compile(r"[0-9]+(\.[0-9]+)?")
POSITION = re.compile(r"[1-9][0-9]*")
SEQ = re.compile(r"[0-9]{5}")
# A misspelled product or status would reach OFBiz and be recorded as a refusal.
PRODUCTS = ("GZ-1000", "GZ-2644")
STATUSES = tuple(
    f"INVOICE_{s}"
    for s in ("IN_PROCESS", "RECEIVED", "SENT", "APPROVED", "READY", "PAID", "WRITEOFF", "CANCELLED")
)


class ScenarioError(ValueError):
    pass


class _Loader(yaml.SafeLoader):
    """Refuses a repeated key. YAML lets the last one win, and a second `holdout` could open a sealed scenario."""

    def construct_mapping(self, node: yaml.MappingNode, deep: bool = False) -> dict:
        seen = set()
        for key_node, _ in node.value:
            key = self.construct_object(key_node, deep=True)
            if key in seen:
                raise ScenarioError(f"field {key} is given twice")
            seen.add(key)
        return super().construct_mapping(node, deep)


@dataclass(frozen=True)
class Line:
    seq: str
    product: str
    qty: str
    price: str


@dataclass(frozen=True)
class Action:
    do: str
    args: dict[str, str]


@dataclass(frozen=True)
class Scenario:
    id: str
    title: str
    group: str
    holdout: bool
    lines: tuple[Line, ...]
    actions: tuple[Action, ...]


def load_scenarios(directory: Path) -> list[Scenario]:
    """Return the scenarios in `directory`, sorted by id."""
    scenarios: dict[str, Scenario] = {}
    for path in sorted(directory.glob("*.yaml")):
        try:
            scenario = _scenario(yaml.load(path.read_text(encoding="utf-8"), _Loader))
            if path.name.split("-")[0] != scenario.id:
                raise ScenarioError(f"id {scenario.id} doesn't match the file name")
            if scenario.id in scenarios:
                raise ScenarioError(f"id {scenario.id} is used by another file")
        except yaml.YAMLError as e:
            raise ScenarioError(f"{path.name}: invalid YAML: {' '.join(str(e).split())}") from e
        except ScenarioError as e:
            raise ScenarioError(f"{path.name}: {e}") from None
        scenarios[scenario.id] = scenario
    if not scenarios:
        raise ScenarioError(f"no scenarios in {directory}")
    return sorted(scenarios.values(), key=lambda s: s.id)


def to_recorder_json(scenarios: list[Scenario], reverse: bool) -> str:
    """Export for the Groovy recorder. `reverse` turns the scenario order, not the actions."""
    ordered = scenarios[::-1] if reverse else scenarios
    return json.dumps([_exported(s) for s in ordered], indent=2)


def input_hash(scenario: Scenario) -> str:
    """Changes when the recorder would get something else, so a stale recording can be found without reading it."""
    return hashlib.sha256(json.dumps(_exported(scenario), sort_keys=True).encode()).hexdigest()


def _exported(s: Scenario) -> dict:
    return {
        "id": s.id,
        "lines": [asdict(line) for line in s.lines],
        "actions": [asdict(action) for action in s.actions],
    }


def _scenario(data: object) -> Scenario:
    data = _fields(data, "scenario", required=("id", "title", "group", "holdout", "lines", "actions"))
    if not isinstance(data["holdout"], bool):
        raise ScenarioError("holdout must be true or false")
    lines = tuple(_line(x, f"line {i}") for i, x in enumerate(_list(data, "lines"), 1))
    prices: dict[str, str] = {}
    for line in lines:
        if line.seq in prices:
            raise ScenarioError(f"seq {line.seq} is used by two lines")
        prices[line.seq] = line.price
    return Scenario(
        id=_text(data["id"], "id"),
        title=_text(data["title"], "title"),
        group=_text(data["group"], "group"),
        holdout=data["holdout"],
        lines=lines,
        actions=tuple(_action(x, f"action {i}", prices) for i, x in enumerate(_list(data, "actions"), 1)),
    )


def _line(data: object, where: str) -> Line:
    data = _fields(data, where, required=("seq", "product", "qty", "price"))
    return Line(
        seq=_seq(data["seq"], f"{where}: seq"),
        product=_one_of(PRODUCTS)(data["product"], f"{where}: product"),
        qty=_decimal(data["qty"], f"{where}: qty"),
        price=_decimal(data["price"], f"{where}: price"),
    )


def _text(value: object, where: str) -> str:
    if not isinstance(value, str):
        raise ScenarioError(f"{where} must be a quoted string, got {value!r}")
    if not value:
        raise ScenarioError(f"{where} is empty")
    return value


def _decimal(value: object, where: str) -> str:
    text = _text(value, where)
    if not DECIMAL.fullmatch(text):
        raise ScenarioError(f"{where} isn't a decimal: {text!r}")
    return text


def _seq(value: object, where: str) -> str:
    text = _text(value, where)
    if not SEQ.fullmatch(text):
        raise ScenarioError(f"{where} must be five digits, got {text!r}")
    return text


def _one_of(allowed: tuple[str, ...]) -> Callable[[object, str], str]:
    def check(value: object, where: str) -> str:
        text = _text(value, where)
        if text not in allowed:
            raise ScenarioError(f"{where} {text!r} isn't one of {', '.join(allowed)}")
        return text

    return check


def _position(value: object, where: str) -> str:
    text = _text(value, where)
    if not POSITION.fullmatch(text):
        raise ScenarioError(f"{where} must be a position from 1, got {text!r}")
    return text


# Action name to its required and optional args, each with its check.
Args = dict[str, Callable[[object, str], str]]
ACTIONS: dict[str, tuple[Args, Args]] = {
    "create_order": ({}, {}),
    "approve_order": ({}, {}),
    "create_shipment": ({}, {}),
    "receive": ({"line": _text, "qty": _decimal}, {"cost": _decimal}),
    "edit_invoice_item": ({"invoice": _position, "item": _position, "price": _decimal}, {}),
    "set_invoice_status": ({"invoice": _position, "status": _one_of(STATUSES)}, {}),
}


def _action(data: object, where: str, prices: dict[str, str]) -> Action:
    if not isinstance(data, dict) or "do" not in data:
        raise ScenarioError(f"{where}: missing field do")
    name = _text(data["do"], f"{where}: do")
    if name not in ACTIONS:
        raise ScenarioError(f"{where}: unknown action {name!r}")
    required, optional = ACTIONS[name]
    where = f"{where} ({name})"
    _fields(data, where, required=("do", *required), optional=tuple(optional))
    checks = required | optional
    args = {key: checks[key](data[key], f"{where}: {key}") for key in checks if key in data}
    if name == "receive":
        if args["line"] not in prices:
            raise ScenarioError(f"{where}: no line with seq {args['line']}")
        args.setdefault("cost", prices[args["line"]])
    return Action(do=name, args=args)


def _fields(data: object, where: str, required: tuple[str, ...], optional: tuple[str, ...] = ()) -> dict:
    if not isinstance(data, dict):
        raise ScenarioError(f"{where} must be a mapping")
    # Unknown first: a misspelled field is also a missing one, and the typo is the useful name.
    for key in data:
        if key not in required and key not in optional:
            raise ScenarioError(f"{where}: unknown field {key}")
    for key in required:
        if key not in data:
            raise ScenarioError(f"{where}: missing field {key}")
    return data


def _list(data: dict, key: str) -> list:
    if not isinstance(data[key], list) or not data[key]:
        raise ScenarioError(f"{key} must be a list with at least one entry")
    return data[key]
