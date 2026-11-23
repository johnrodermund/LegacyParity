"""Opening the holdout, on a made-up set. Never the real recordings, and never the real holdout inputs."""

import base64
import json
import shutil
import subprocess
from dataclasses import replace
from pathlib import Path

import pytest
from sqlalchemy.orm import sessionmaker

from legacy_parity.core import rules
from legacy_parity.core.service import Core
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
def made_up(tmp_path, engine, reference, monkeypatch):
    """Two open scenarios and five holdout ones, recorded from the core itself, in a frozen copy of the code."""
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
    code = tmp_path / "code"
    shutil.copytree(ROOT / "src", code / "src", ignore=shutil.ignore_patterns("__pycache__"))
    (code / "recordings").mkdir()
    for name in ("reference.json", "inputs.json"):
        shutil.copy(ROOT / "recordings" / name, code / "recordings" / name)
    shutil.copy(ROOT / "uv.lock", code / "uv.lock")
    monkeypatch.setattr(command, "CODE_ROOT", code)
    monkeypatch.setattr(command, "frozen_commit", lambda root: "f" * 40)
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


def opened(made_up):
    return json.loads(marker(made_up).read_text(encoding="utf-8"))


def test_stays_sealed_without_the_flag(run, made_up, capsys):
    assert run() == 0
    assert not marker(made_up).exists()
    assert capsys.readouterr().out.splitlines() == ["open: 2 of 2 match", "holdout: sealed"]


def test_opens_once_and_reports_separately(run, made_up, capsys):
    assert run("--open-holdout") == 0
    out = capsys.readouterr().out.splitlines()
    assert out == ["open: 2 of 2 match", "holdout: 5 of 5 match", "code unchanged since the holdout was opened"]
    report = (made_up[0] / "out/report.md").read_text(encoding="utf-8")
    assert report.index("| 02 |") < report.index("## Holdout") < report.index("| 03 |")


def test_marker_holds_commit_code_hash_and_first_count(run, made_up):
    run("--open-holdout")
    content = opened(made_up)
    assert content["commit"] == "f" * 40 and content["tag"] == "core-frozen" and content["date"]
    assert content["code"] == command.code_hash(made_up[0] / "code")
    assert content["first"] == "holdout: 5 of 5 match"


def test_first_count_is_kept_when_later_runs_differ(run, made_up, capsys, monkeypatch):
    run("--open-holdout")
    monkeypatch.setitem(rules.ALL, "R6", replace(rules.ALL["R6"], run=lambda *_: None))
    capsys.readouterr()
    run()
    out = capsys.readouterr().out
    assert "holdout: 0 of 5 match" in out and "first count: holdout: 5 of 5 match" in out
    assert opened(made_up)["first"] == "holdout: 5 of 5 match"


def test_refuses_while_an_open_scenario_differs(run, made_up, capsys, monkeypatch):
    monkeypatch.setitem(rules.ALL, "R4", replace(rules.ALL["R4"], run=lambda *_: None))
    assert run("--open-holdout") == 2
    assert not marker(made_up).exists()
    captured = capsys.readouterr()
    assert "open scenarios" in captured.err and "holdout: " not in captured.out


def test_refuses_unless_the_code_is_frozen(run, made_up, capsys, monkeypatch):
    def not_frozen(root):
        raise command.CannotCheck("not at the tag")

    monkeypatch.setattr(command, "frozen_commit", not_frozen)
    assert run("--open-holdout") == 2
    assert "not at the tag" in capsys.readouterr().err
    assert not marker(made_up).exists()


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


@pytest.mark.parametrize("content", [b"not base64 at all!", base64.b64encode(b"not gzip")])
def test_refuses_if_a_sealed_recording_is_unreadable(run, made_up, capsys, content):
    (made_up[0] / "recordings/holdout/05.sealed").write_bytes(content)
    assert run("--open-holdout") == 2
    assert "05" in capsys.readouterr().err
    assert not marker(made_up).exists()


def test_refuses_if_a_sealed_file_holds_another_scenario(run, made_up, capsys):
    holdout = made_up[0] / "recordings/holdout"
    (holdout / "05.sealed").write_bytes((holdout / "06.sealed").read_bytes())
    assert run("--open-holdout") == 2
    assert "05" in capsys.readouterr().err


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


def test_core_error_in_the_holdout_counts_as_a_miss(run, made_up, capsys, monkeypatch):
    real = Core.set_invoice_status

    def fails_for_holdout(self, invoice_id, status_id):
        if self.session.info.get("holdout"):
            raise ZeroDivisionError("only the type is shown")
        return real(self, invoice_id, status_id)

    monkeypatch.setattr(Core, "set_invoice_status", fails_for_holdout)
    monkeypatch.setattr(command, "_mark_holdout_session", lambda session: session.info.update(holdout=True))
    assert run("--open-holdout") == 1
    assert "holdout: 0 of 5 match" in capsys.readouterr().out
    report = (made_up[0] / "out/report.md").read_text(encoding="utf-8")
    assert "raised ZeroDivisionError" in report and "only the type" not in report
    assert opened(made_up)["first"] == "holdout: 0 of 5 match"


def test_opened_holdout_is_reported_by_later_runs(run, capsys):
    run("--open-holdout")
    capsys.readouterr()
    assert run() == 0
    assert "holdout: 5 of 5 match" in capsys.readouterr().out


@pytest.mark.parametrize("path", ["src/legacy_parity/normalize.py", "src/legacy_parity/parity/replay.py",
                                  "recordings/reference.json", "uv.lock"])  # fmt: skip
def test_changed_code_is_reported(run, made_up, capsys, path):
    run("--open-holdout")
    with (made_up[0] / "code" / path).open("a", encoding="utf-8") as f:
        f.write("\n")
    capsys.readouterr()
    run()
    assert "code changed since the holdout was opened" in capsys.readouterr().out


def test_hash_ignores_line_endings_but_not_names(tmp_path):
    def tree(name, file, text):
        path = tmp_path / name / "src/legacy_parity" / file
        path.parent.mkdir(parents=True)
        path.write_bytes(text)
        return command.code_hash(tmp_path / name)

    a, b, c = tree("a", "m.py", b"x = 1\n"), tree("b", "m.py", b"x = 1\r\n"), tree("c", "n.py", b"x = 1\n")
    assert a == b != c


def test_hash_of_nothing_is_an_error(tmp_path):
    with pytest.raises(ValueError):
        command.code_hash(tmp_path)


def test_marker_without_a_hash_is_an_error(run, made_up, capsys):
    marker(made_up).write_text("", encoding="utf-8")
    assert run() == 2
    assert "HOLDOUT_OPENED" in capsys.readouterr().err


# The git check, on a real repository


def git(folder, *args):
    return subprocess.run(["git", "-C", str(folder), *args], capture_output=True, text=True, check=True).stdout.strip()


@pytest.fixture
def repository(tmp_path):
    git(tmp_path, "init", "-q")
    git(tmp_path, "config", "user.email", "test@example.com")
    git(tmp_path, "config", "user.name", "test")
    (tmp_path / "a.py").write_text("x = 1\n", encoding="utf-8")
    git(tmp_path, "add", ".")
    git(tmp_path, "commit", "-qm", "one")
    return tmp_path


@pytest.mark.git
def test_frozen_commit_is_the_tagged_head(repository):
    git(repository, "tag", "core-frozen")
    assert command.frozen_commit(repository) == git(repository, "rev-parse", "HEAD")


@pytest.mark.git
def test_no_tag_is_refused(repository):
    with pytest.raises(command.CannotCheck, match="core-frozen"):
        command.frozen_commit(repository)


@pytest.mark.git
def test_head_past_the_tag_is_refused(repository):
    git(repository, "tag", "core-frozen")
    (repository / "a.py").write_text("x = 2\n", encoding="utf-8")
    git(repository, "commit", "-qam", "two")
    with pytest.raises(command.CannotCheck, match="core-frozen"):
        command.frozen_commit(repository)


@pytest.mark.git
def test_uncommitted_change_is_refused(repository):
    git(repository, "tag", "core-frozen")
    (repository / "a.py").write_text("x = 2\n", encoding="utf-8")
    with pytest.raises(command.CannotCheck, match="uncommitted"):
        command.frozen_commit(repository)
