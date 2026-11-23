import base64
import copy
import gzip
import json

import pytest

from legacy_parity.recordings import HoldoutSealed, RecordingError, check, load, write
from legacy_parity.scenarios import Action, Line, Scenario, input_hash

HEADER = {"ofbizCommit": "ed7d8095", "date": "2026-11-22"}


def scenario(id_, holdout=False):
    actions = (Action("create_order", {}), Action("approve_order", {}))
    return Scenario(id_, f"Scenario {id_}", "receive", holdout, (Line("00001", "GZ-1000", "10", "20"),), actions)


def raw_pass(id_, total="200.00"):
    """The two events of scenario `id_`; `total` only affects the second."""
    return [
        {
            "scenario": id_,
            "index": i,
            "action": action,
            "outcome": "ok",
            "state": {
                "order": {"statusId": status, "grandTotal": amount},
                "items": [],
                "shipments": [],
                "receipts": [],
                "inventory": [],
                "invoices": [],
            },
            "ledger": [],
        }
        for i, (action, status, amount) in enumerate(
            [("create_order", "ORDER_CREATED", "200.00"), ("approve_order", "ORDER_APPROVED", total)]
        )
    ]


S1, S2, S3 = scenario("01"), scenario("02"), scenario("03", holdout=True)
P, P2, P3 = raw_pass("01"), raw_pass("02"), raw_pass("03")
P_OTHER_AMOUNT = raw_pass("01", total="200.01")


def test_three_equal_passes_are_stable():
    result = check([S1], [P, P, P])
    assert result.stable.keys() == {"01"}
    assert [s["state"]["order"]["grandTotal"] for s in result.stable["01"]] == ["200", "200"]
    assert result.unstable == [] and result.missing == []


@pytest.mark.parametrize("odd", [0, 1, 2])
def test_one_different_pass_is_unstable(odd):
    passes = [P, P, P]
    passes[odd] = P_OTHER_AMOUNT
    r = check([S1], passes)
    assert r.unstable == ["01"] and "01" not in r.stable


def test_scale_difference_is_stable():
    assert check([S1], [P, raw_pass("01", total="200.000"), P]).stable.keys() == {"01"}


def test_truncated_pass_is_missing_not_stable():
    r = check([S1], [P, P, P[:-1]])
    assert r.missing == ["01"] and r.stable == {} and r.unstable == []


def test_scenario_absent_from_every_pass_is_missing():
    r = check([S1, S2], [P, P, P])
    assert r.missing == ["02"] and r.stable.keys() == {"01"}


def test_repeated_or_wrong_events_are_missing_not_stable():
    doubled = P + P
    wrong_action = copy.deepcopy(P)
    wrong_action[1]["action"] = "receive"
    for events in (doubled, wrong_action, P[::-1]):
        r = check([S1], [events] * 3)
        assert r.missing == ["01"] and r.stable == {}


def test_scenario_order_inside_a_pass_is_ignored():
    r = check([S1, S2], [P + P2, P2 + P, P + P2])
    assert r.stable.keys() == {"01", "02"}


def test_event_of_an_unknown_scenario_is_an_error():
    with pytest.raises(RecordingError, match="02"):
        check([S1], [P + P2] * 3)


def test_no_passes_is_an_error():
    with pytest.raises(RecordingError, match="passes"):
        check([S1], [])


def test_bad_event_is_named_without_its_values():
    bad = copy.deepcopy(P3)
    bad[0]["state"]["order"]["grandTotal"] = 987.65
    with pytest.raises(RecordingError, match="03") as caught:
        check([S3], [P3, bad, P3])
    assert "987" not in str(caught.value)
    assert caught.value.__suppress_context__


def test_write_then_load_open_scenarios(tmp_path):
    result = check([S1, S3], [P + P3] * 3)
    write(tmp_path, [S1, S3], result, HEADER)
    assert load(tmp_path) == {"01": result.stable["01"]}
    text = (tmp_path / "ofbiz" / "01.json").read_text(encoding="utf-8")
    assert json.loads(text)["header"] == HEADER
    assert text == json.dumps(json.loads(text), indent=2, sort_keys=True) + "\n"


def test_holdout_is_not_readable_as_text(tmp_path):
    write(tmp_path, [S3], check([S3], [P3] * 3), HEADER)
    assert not (tmp_path / "ofbiz" / "03.json").exists()
    sealed = (tmp_path / "holdout" / "03.sealed").read_text()
    assert "ORDER_" not in sealed
    content = json.loads(gzip.decompress(base64.b64decode(sealed)))
    assert content["header"] == HEADER
    assert content["steps"][1]["state"]["order"]["statusId"] == "ORDER_APPROVED"


def test_sealing_twice_gives_the_same_file(tmp_path, monkeypatch):
    result = check([S3], [P3] * 3)
    write(tmp_path / "a", [S3], result, HEADER)
    monkeypatch.setattr("time.time", lambda: 1.0)
    write(tmp_path / "b", [S3], result, HEADER)
    assert (tmp_path / "a/holdout/03.sealed").read_bytes() == (tmp_path / "b/holdout/03.sealed").read_bytes()


def test_holdout_needs_the_marker(tmp_path):
    write(tmp_path, [S1, S3], check([S1, S3], [P + P3] * 3), HEADER)
    with pytest.raises(HoldoutSealed):
        load(tmp_path, holdout=True)
    (tmp_path / "HOLDOUT_OPENED").touch()
    assert load(tmp_path, holdout=True).keys() == {"03"}
    assert load(tmp_path).keys() == {"01"}


def test_scenario_no_longer_stable_loses_its_old_file(tmp_path):
    write(tmp_path, [S1, S2, S3], check([S1, S2, S3], [P + P2 + P3] * 3), HEADER)
    write(tmp_path, [S1, S2, S3], check([S1, S2, S3], [P + P2, P_OTHER_AMOUNT + P2, P + P2]), HEADER)
    assert load(tmp_path).keys() == {"02"}
    assert list((tmp_path / "holdout").iterdir()) == []


def test_inputs_of_open_and_sealed_scenarios_can_be_checked_without_opening(tmp_path):
    write(tmp_path, [S1, S2, S3], check([S1, S2, S3], [P + P3] * 3), HEADER)
    inputs = json.loads((tmp_path / "inputs.json").read_text(encoding="utf-8"))
    assert inputs == {"01": input_hash(S1), "03": input_hash(S3)}
