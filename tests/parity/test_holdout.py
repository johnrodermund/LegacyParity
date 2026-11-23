"""Opening the holdout, on a made-up set. Never the real recordings, and never the real holdout inputs."""

import json
import shutil
from dataclasses import replace
from pathlib import Path

import pytest
from sqlalchemy.orm import sessionmaker

from legacy_parity.core import rules
from legacy_parity.parity import __main__ as command
from legacy_parity.parity.replay import replay
from legacy_parity.recordings import check, write
from legacy_parity.scenarios import load_scenarios

ROOT = Path(__file__).parents[2]
SCENARIO = """\
id: "{id}"
title: Made up {id}
group: test
holdout: {holdout}
lines:
  - {{seq: "00001", product: GZ-1000, qty: "10", price: "20"}}
actions:
  - {{do: create_order}}
  - {{do: approve_order}}
  - {{do: create_shipment}}
  - {{do: receive, line: "00001", qty: "10"}}
  - {{do: set_invoice_status, invoice: "1", status: INVOICE_READY}}
"""


@pytest.fixture
def made_up(tmp_path, engine, reference):
    """Two open scenarios and five holdout ones, recorded from the core itself."""
    scenarios = tmp_path / "scenarios"
    scenarios.mkdir()
    for n in range(1, 8):
        text = SCENARIO.format(id=f"{n:02d}", holdout="true" if n > 2 else "false")
        (scenarios / f"{n:02d}-x.yaml").write_text(text, encoding="utf-8")
    loaded = load_scenarios(scenarios)
    with sessionmaker(engine)() as session:
        events = [e for s in loaded for e in replay(s, session, reference)]
        session.rollback()
    record(tmp_path, loaded, events)
    (tmp_path / "recordings/reference.json").write_bytes((ROOT / "recordings/reference.json").read_bytes())
    return tmp_path, loaded, events


def record(folder, scenarios, events):
    write(folder / "recordings", scenarios, check(scenarios, [events]), {})


@pytest.fixture
def run(made_up, engine):
    folder = made_up[0]

    def run(*argv):
        paths = ["--scenarios", folder / "scenarios", "--recordings", folder / "recordings", "--out", folder / "out"]
        return command.main([*map(str, paths), *argv], session_factory=sessionmaker(engine))

    return run


def marker(made_up):
    return made_up[0] / "recordings/HOLDOUT_OPENED"


def test_stays_sealed_without_the_flag(run, made_up, capsys):
    assert run() == 0
    assert not marker(made_up).exists()
    assert capsys.readouterr().out.splitlines() == ["open: 2 of 2 match", "holdout: sealed"]


def test_opens_once_and_reports_separately(run, made_up, capsys):
    assert run("--open-holdout") == 0
    out = capsys.readouterr().out.splitlines()
    assert out == ["open: 2 of 2 match", "holdout: 5 of 5 match", "core unchanged since the holdout was opened"]
    report = (made_up[0] / "out/report.md").read_text(encoding="utf-8")
    assert report.index("| 02 |") < report.index("## Holdout") < report.index("| 03 |")


def test_marker_holds_the_core_hash(run, made_up):
    run("--open-holdout")
    content = json.loads(marker(made_up).read_text(encoding="utf-8"))
    assert content["core"] == command.core_hash(ROOT / "src/legacy_parity/core")
    assert content["tag"] == "core-frozen" and content["date"]


def test_refuses_while_an_open_scenario_differs(run, made_up, capsys, monkeypatch):
    monkeypatch.setitem(rules.ALL, "R4", replace(rules.ALL["R4"], run=lambda *_: None))
    assert run("--open-holdout") == 2
    assert not marker(made_up).exists()
    captured = capsys.readouterr()
    assert "open scenarios" in captured.err and "holdout: " not in captured.out


def test_refuses_to_open_twice(run, made_up, capsys):
    run("--open-holdout")
    before = marker(made_up).read_bytes()
    assert run("--open-holdout") == 2
    assert "already" in capsys.readouterr().err
    assert marker(made_up).read_bytes() == before


def test_refuses_if_a_sealed_recording_is_missing(run, made_up, capsys):
    (made_up[0] / "recordings/holdout/05.sealed").unlink()
    assert run("--open-holdout") == 2
    assert "05" in capsys.readouterr().err
    assert not marker(made_up).exists()


def test_holdout_miss_exits_1_and_is_listed(run, made_up, capsys):
    folder, scenarios, events = made_up
    for event in events:
        if event["scenario"] == "04" and event["index"] == 4:
            event["state"]["order"]["grandTotal"] = "201.00"
    record(folder, scenarios, events)
    assert run("--open-holdout") == 1
    assert capsys.readouterr().out.splitlines()[:2] == ["open: 2 of 2 match", "holdout: 4 of 5 match"]
    report = (folder / "out/report.md").read_text(encoding="utf-8")
    assert "step 5 set_invoice_status: state.order.grandTotal: expected '201', got '200'" in report


def test_opened_holdout_is_reported_by_later_runs(run, capsys):
    run("--open-holdout")
    capsys.readouterr()
    assert run() == 0
    assert "holdout: 5 of 5 match" in capsys.readouterr().out


def test_changed_core_is_reported(run, tmp_path, capsys, monkeypatch):
    run("--open-holdout")
    changed = tmp_path / "core"
    shutil.copytree(ROOT / "src/legacy_parity/core", changed)
    (changed / "orders.py").write_text("# changed\n", encoding="utf-8")
    monkeypatch.setattr(command, "CORE", changed)
    run()
    assert "core changed since the holdout was opened" in capsys.readouterr().out


def test_hash_ignores_line_endings_but_not_names(tmp_path):
    for name, text in (("a", b"x = 1\n"), ("b", b"x = 1\r\n")):
        (tmp_path / name).mkdir()
        (tmp_path / name / "m.py").write_bytes(text)
    (tmp_path / "c").mkdir()
    (tmp_path / "c" / "n.py").write_bytes(b"x = 1\n")
    a, b, c = (command.core_hash(tmp_path / name) for name in "abc")
    assert a == b != c


def test_hash_of_nothing_is_an_error(tmp_path):
    with pytest.raises(ValueError):
        command.core_hash(tmp_path)


def test_old_marker_without_a_hash_is_an_error(run, made_up, capsys):
    marker(made_up).write_text("", encoding="utf-8")
    assert run() == 2
    assert "HOLDOUT_OPENED" in capsys.readouterr().err
