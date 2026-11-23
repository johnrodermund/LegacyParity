import json
import shutil
import subprocess
from pathlib import Path

import pytest

from legacy_parity.record import main
from legacy_parity.recordings import load

ROOT = Path(__file__).parent.parent
REFERENCE = {"arithmetic": {"ledger.decimals": "4"}, "statusValidChange": [], "accounting": {}}


def fake_events(scenario, total="200.00"):
    return [
        {
            "scenario": scenario["id"],
            "index": i,
            "action": action["do"],
            "outcome": "ok",
            "state": {
                "order": {"statusId": "ORDER_COMPLETED", "grandTotal": total},
                "items": [],
                "shipments": [],
                "receipts": [],
                "inventory": [],
                "invoices": [],
            },
            "ledger": [],
        }
        for i, action in enumerate(scenario["actions"])
    ]


class FakeDocker:
    """Answers the docker commands `main` runs, writing what the container would."""

    def __init__(self, image_exists=True, build_exit=0, run_exit=0):
        self.commands, self.first_ids = [], []
        self.image_exists, self.build_exit, self.run_exit = image_exists, build_exit, run_exit

    def __call__(self, command, log):
        self.commands.append(command)
        if command[:3] == ["docker", "image", "inspect"]:
            return 0 if self.image_exists else 1
        if command[:2] == ["docker", "build"]:
            return self.build_exit
        assert command[:2] == ["docker", "run"]
        io = Path(next(a for a in command if a.endswith(":/io")).removesuffix(":/io"))
        scenarios = json.loads((io / "scenarios.json").read_text(encoding="utf-8"))
        self.first_ids.append(scenarios[0]["id"])
        (io / "raw.jsonl").write_text(self.raw(scenarios), encoding="utf-8")
        (io / "reference.json").write_text(json.dumps(self.reference()), encoding="utf-8")
        log.write_text("ORDER_COMPLETED", encoding="utf-8")
        return self.run_exit

    @property
    def runs(self):
        return [c for c in self.commands if c[:2] == ["docker", "run"]]

    def raw(self, scenarios):
        return "".join(json.dumps(e) + "\n" for s in scenarios for e in fake_events(s))

    def reference(self):
        return REFERENCE


class FakeDropping(FakeDocker):
    def __init__(self, id_):
        super().__init__()
        self.id = id_

    def raw(self, scenarios):
        return super().raw([s for s in scenarios if s["id"] != self.id])


class FakeUnstable(FakeDocker):
    """Scenario 02 has another total in the second pass."""

    def raw(self, scenarios):
        if len(self.runs) == 2:
            return "".join(
                json.dumps(e) + "\n" for s in scenarios for e in fake_events(s, "1.00" if s["id"] == "02" else "200.00")
            )
        return super().raw(scenarios)


class FakeCut(FakeDocker):
    """The container dies in the middle of its last line."""

    def raw(self, scenarios):
        return super().raw(scenarios)[:-20]


@pytest.fixture
def run(tmp_path):
    def run(*argv, runner):
        folders = ["--recordings", str(tmp_path / "recordings"), "--build-dir", str(tmp_path / "build")]
        return main([*argv, *folders], runner=runner)

    return run


def raw_folders(tmp_path):
    return [p for p in (tmp_path / "build").iterdir() if p.is_dir()]


def test_pass_order_is_forward_reverse_forward(run):
    fake = FakeDocker()
    assert run("--no-write", runner=fake) == 0
    assert fake.first_ids == ["01", "20", "01"]


def test_each_pass_is_a_limited_container_without_network(run):
    fake = FakeDocker()
    run("--no-write", runner=fake)
    assert len({a for c in fake.runs for a in c if a.endswith(":/io")}) == 3
    for command in fake.runs:
        text = " ".join(command)
        assert "--rm" in command and "--memory 4g" in text and "--network none" in text
        assert "legacyparity-ofbiz:ed7d8095" in command


def test_image_built_only_when_absent(run):
    present, absent = FakeDocker(), FakeDocker(image_exists=False)
    run("--no-write", runner=present)
    run("--no-write", runner=absent)
    assert not any(c[:2] == ["docker", "build"] for c in present.commands)
    assert sum(c[:2] == ["docker", "build"] for c in absent.commands) == 1


def test_failed_build_stops_before_recording(run):
    fake = FakeDocker(image_exists=False, build_exit=1)
    assert run("--no-write", runner=fake) == 1
    assert fake.runs == []


def test_bad_scenario_stops_before_docker(tmp_path, run, capsys):
    (tmp_path / "bad").mkdir()
    (tmp_path / "bad" / "01-x.yaml").write_text('id: "01"\n', encoding="utf-8")
    fake = FakeDocker()
    assert run("--scenarios", str(tmp_path / "bad"), runner=fake) == 2
    assert fake.commands == []
    assert "01-x.yaml" in capsys.readouterr().err


def test_missing_scenario_exits_1_and_is_named(run, capsys):
    assert run("--no-write", runner=FakeDropping("07")) == 1
    out = capsys.readouterr().out
    assert "19 stable, 0 unstable, 1 missing" in out and "missing: 07" in out


def test_unstable_scenario_exits_1_and_is_named(run, capsys):
    assert run("--no-write", runner=FakeUnstable()) == 1
    out = capsys.readouterr().out
    assert "19 stable, 1 unstable, 0 missing" in out and "unstable: 02" in out


def test_line_cut_off_by_a_dying_container_is_a_missing_scenario(run, capsys):
    assert run("--no-write", runner=FakeCut()) == 1
    assert "missing: 01, 20" in capsys.readouterr().out


def test_no_values_printed(run, capsys):
    run("--no-write", runner=FakeDocker())
    captured = capsys.readouterr()
    assert "ORDER_COMPLETED" not in captured.out + captured.err


def test_stable_run_writes_recordings_and_reference(tmp_path, run, capsys):
    assert run(runner=FakeDocker()) == 0
    assert "20 stable, 0 unstable, 0 missing" in capsys.readouterr().out
    recordings = tmp_path / "recordings"
    assert len(load(recordings)) == 15
    assert len(list((recordings / "holdout").glob("*.sealed"))) == 5
    assert json.loads((recordings / "reference.json").read_text(encoding="utf-8")) == REFERENCE
    header = json.loads((recordings / "ofbiz" / "01.json").read_text(encoding="utf-8"))["header"]
    assert header["ofbizCommit"] == "ed7d8095d378beb8f81285f69e8890bb8bc1fd74"
    assert header["user"] == "system" and header["passes"] == 3
    assert header["demoData"] and header["date"]


def test_failed_container_writes_nothing(tmp_path, run):
    assert run(runner=FakeDocker(run_exit=1)) == 1
    assert not (tmp_path / "recordings").exists()


def test_reference_that_changes_between_passes_writes_nothing(tmp_path, run, capsys):
    fake = FakeDocker()
    fake.reference = lambda: {"run": len(fake.runs)}
    assert run(runner=fake) == 1
    assert "reference.json" in capsys.readouterr().out
    assert not (tmp_path / "recordings").exists()


def test_no_write_writes_nothing(tmp_path, run):
    run("--no-write", runner=FakeDocker())
    assert not (tmp_path / "recordings").exists()


def test_raw_results_are_deleted_even_when_a_run_fails(tmp_path, run):
    for fake in (FakeDocker(), FakeDropping("07"), FakeDocker(run_exit=1)):
        run("--no-write", runner=fake)
        assert raw_folders(tmp_path) == []


def test_raw_results_are_deleted_when_checking_fails(tmp_path, run):
    fake = FakeDocker()
    fake.raw = lambda scenarios: json.dumps(fake_events({"id": "99", "actions": [{"do": "receive"}]})[0]) + "\n"
    assert run("--no-write", runner=fake) == 1
    assert raw_folders(tmp_path) == []


def test_only_records_those_and_keeps_the_raw_results(tmp_path, run, capsys):
    fake = FakeDocker()
    assert run("--only", "01,06", "--passes", "1", "--no-write", runner=fake) == 0
    assert "2 captured" in capsys.readouterr().out
    [raw] = (tmp_path / "build").rglob("raw.jsonl")
    assert {json.loads(x)["scenario"] for x in raw.read_text(encoding="utf-8").splitlines()} == {"01", "06"}


@pytest.mark.parametrize(
    "argv",
    [
        pytest.param(["--only", "03", "--no-write"], id="holdout"),
        pytest.param(["--only", "01,03", "--no-write"], id="holdout among others"),
        pytest.param(["--only", "99", "--no-write"], id="unknown id"),
        pytest.param(["--only", "01"], id="partial set would overwrite the reference"),
        pytest.param(["--passes", "1"], id="one pass isn't a stability check"),
        pytest.param(["--passes", "0", "--no-write"], id="no passes"),
    ],
)
def test_refused_before_docker(run, argv):
    fake = FakeDocker()
    assert run(*argv, runner=fake) == 2
    assert fake.commands == []


def test_shell_and_groovy_are_lf():
    for p in ("recorder/run.sh", "recorder/ParityRecorder.groovy"):
        assert b"\r\n" not in (ROOT / p).read_bytes()


@pytest.mark.git
def test_checkout_keeps_shell_and_groovy_lf():
    if not shutil.which("git"):
        pytest.skip("no git")
    out = subprocess.run(
        ["git", "check-attr", "eol", "recorder/run.sh", "recorder/ParityRecorder.groovy"],
        cwd=ROOT, capture_output=True, text=True, check=True,
    ).stdout  # fmt: skip
    assert out.count("eol: lf") == 2


@pytest.mark.parametrize("ids", ["1,6", "1, 6"])
def test_only_accepts_ids_powershell_has_turned_into_numbers(run, capsys, ids):
    assert run("--only", ids, "--passes", "1", "--no-write", runner=FakeDocker()) == 0
    assert "2 captured" in capsys.readouterr().out


def test_unpadded_holdout_id_is_still_refused(run):
    assert run("--only", "3", "--no-write", runner=FakeDocker()) == 2


def test_half_written_reference_still_names_the_missing_scenarios(tmp_path, run, capsys):
    class DiesEarly(FakeDocker):
        def __call__(self, command, log):
            code = super().__call__(command, log)
            for path in (tmp_path / "build").rglob("reference.json"):
                path.write_text('{"arith', encoding="utf-8")
            return code

        def raw(self, scenarios):
            return super().raw(scenarios[:1])

    assert run(runner=DiesEarly(run_exit=137)) == 1
    out = capsys.readouterr().out
    assert "missing: 01, 02" in out and "reference.json is missing" in out
    assert not (tmp_path / "recordings").exists()


def test_raw_results_that_cannot_be_deleted_are_reported(tmp_path, run, capsys, monkeypatch):
    def locked(path):
        raise PermissionError(13, "in use", str(path))

    monkeypatch.setattr("legacy_parity.record.shutil.rmtree", locked)
    assert run("--no-write", runner=FakeDocker()) == 1
    out = capsys.readouterr().out
    assert "20 stable" in out and "delete it by hand" in out


@pytest.mark.git
def test_git_ignores_raw_results_wherever_the_repository_is_cloned(tmp_path, run):
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    run("--only", "01", "--no-write", runner=FakeDocker())
    assert list((tmp_path / "build").rglob("raw.jsonl"))
    out = subprocess.run(["git", "status", "--porcelain", "-uall"], cwd=tmp_path, capture_output=True, text=True, check=True)
    assert out.stdout == ""


def test_raw_results_left_by_a_killed_run_stop_the_next_one(tmp_path, run, capsys):
    left = tmp_path / "build" / "record-killed" / "pass-1"
    left.mkdir(parents=True)
    (left / "raw.jsonl").write_text("ORDER_COMPLETED", encoding="utf-8")
    fake = FakeDocker()
    assert run("--no-write", runner=fake) == 1
    assert fake.commands == []
    out = capsys.readouterr().out
    assert "record-killed" in out and "ORDER_COMPLETED" not in out


def test_raw_results_kept_by_only_do_not_stop_the_next_run(run):
    run("--only", "01", "--no-write", runner=FakeDocker())
    assert run("--no-write", runner=FakeDocker()) == 0
