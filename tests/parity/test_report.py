import json
import shutil
from dataclasses import replace
from pathlib import Path

import pytest
from sqlalchemy.orm import sessionmaker

from legacy_parity.core import rules
from legacy_parity.parity.__main__ import main

ROOT = Path(__file__).parents[2]
HOLDOUT = ("03", "08", "11", "13", "17")


@pytest.fixture
def run(engine, tmp_path):
    """On a copy of the recordings with the holdout sealed again, whether or not the real one has been opened."""
    sealed = tmp_path / "sealed"
    shutil.copytree(ROOT / "recordings", sealed, ignore=shutil.ignore_patterns("HOLDOUT_OPENED"))

    def run(*argv):
        paths = ["--out", str(tmp_path / "out"), "--recordings", str(sealed)]
        return main([*paths, *argv], session_factory=sessionmaker(engine))

    return run


@pytest.fixture
def report(tmp_path):
    return lambda: (tmp_path / "out/report.md").read_text(encoding="utf-8")


def test_all_match_exits_0_and_reports(run, report, capsys):
    assert run() == 0
    out = capsys.readouterr().out
    assert "open: 15 of 15 match" in out and "holdout: sealed" in out
    rows = [line for line in report().splitlines() if line.startswith("| ") and line[2:4].isdigit()]
    assert len(rows) == 15 and all("match" in row for row in rows)


def test_difference_exits_1_and_is_listed(run, report, capsys, monkeypatch):
    monkeypatch.setitem(rules.ALL, "R5", replace(rules.ALL["R5"], run=lambda *_: None))
    assert run() == 1
    assert "open: 11 of 15 match" in capsys.readouterr().out  # 06, 07, 09 and 10 need R5
    assert "step 4 receive: state.items[0].quantity: expected '12', got '10'" in report()


def test_running_leaves_nothing_in_the_database(run, engine):
    from sqlalchemy import func, select

    from legacy_parity.core.models import OrderHeader

    run()
    with engine.connect() as connection:
        assert connection.scalar(select(func.count()).select_from(OrderHeader)) == 0


def test_own_database_schema_is_dropped(tmp_path, engine):
    from sqlalchemy import inspect

    before = set(inspect(engine).get_schema_names())
    assert main(["--out", str(tmp_path / "out")]) == 0
    assert set(inspect(engine).get_schema_names()) == before


def test_no_database_exits_2(tmp_path, capsys, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://parity:parity@127.0.0.1:1/parity")
    assert main(["--out", str(tmp_path / "out")]) == 2
    captured = capsys.readouterr()
    assert "DATABASE_URL" in captured.err
    assert " of " not in captured.out and not (tmp_path / "out/report.md").exists()


def test_old_report_does_not_survive_a_failed_run(run, tmp_path, monkeypatch):
    run()
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://parity:parity@127.0.0.1:1/parity")
    assert main(["--out", str(tmp_path / "out")]) == 2
    assert not (tmp_path / "out/report.md").exists()


def test_missing_recording_exits_2_and_is_named(run, tmp_path, capsys):
    shutil.copytree(ROOT / "recordings", tmp_path / "recordings", ignore=shutil.ignore_patterns("*.sealed"))
    (tmp_path / "recordings/ofbiz/06.json").unlink()
    assert run("--recordings", str(tmp_path / "recordings")) == 2
    assert "06" in capsys.readouterr().err


def test_unreadable_recording_exits_2(run, tmp_path, capsys):
    shutil.copytree(ROOT / "recordings", tmp_path / "recordings", ignore=shutil.ignore_patterns("*.sealed"))
    (tmp_path / "recordings/ofbiz/06.json").write_text("{", encoding="utf-8")
    assert run("--recordings", str(tmp_path / "recordings")) == 2
    assert "recordings" in capsys.readouterr().err


def test_recording_of_other_inputs_exits_2(run, tmp_path, capsys):
    shutil.copytree(ROOT / "recordings", tmp_path / "recordings", ignore=shutil.ignore_patterns("*.sealed"))
    inputs = tmp_path / "recordings/inputs.json"
    inputs.write_text(json.dumps(json.loads(inputs.read_text()) | {"06": "changed"}), encoding="utf-8")
    assert run("--recordings", str(tmp_path / "recordings")) == 2
    assert "06" in capsys.readouterr().err


def test_sealed_holdout_is_not_replayed(run, report, capsys):
    run()
    for line in (report() + capsys.readouterr().out).splitlines():
        assert not line.startswith(tuple(f"| {id_}" for id_ in HOLDOUT))


def test_output_folder_ignores_itself(run, tmp_path):
    run()
    assert (tmp_path / "out/.gitignore").read_text() == "*\n"


def test_database_lost_during_the_run_exits_2(run, tmp_path, capsys, monkeypatch):
    from sqlalchemy.exc import OperationalError

    from legacy_parity.parity import __main__ as command

    def lost(*_):
        raise OperationalError("SELECT 1", {}, Exception("server closed the connection unexpectedly"))

    monkeypatch.setattr(command, "replay", lost)
    assert run() == 2
    captured = capsys.readouterr()
    assert "DATABASE_URL" in captured.err and " of " not in captured.out
    assert not (tmp_path / "out/report.md").exists()
