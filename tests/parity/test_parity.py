"""The core against OFBiz's recorded results. Open scenarios only: the holdout has its own command."""

from dataclasses import replace
from pathlib import Path

import pytest

from legacy_parity.core import rules
from legacy_parity.normalize import normalize
from legacy_parity.parity.compare import differences
from legacy_parity.parity.replay import replay
from legacy_parity.recordings import load
from legacy_parity.scenarios import load_scenarios

ROOT = Path(__file__).parents[2]
OPEN = [s for s in load_scenarios(ROOT / "scenarios") if not s.holdout]
RECORDED = load(ROOT / "recordings")


def compare(scenario, session, reference):
    return differences(RECORDED[scenario.id], normalize(replay(scenario, session, reference)))


@pytest.mark.parametrize("scenario", OPEN, ids=lambda s: s.id)
def test_matches_ofbiz(scenario, session, reference):
    assert compare(scenario, session, reference) == []


def test_all_fifteen_are_compared():
    assert len(OPEN) == 15 == len(RECORDED)


@pytest.mark.parametrize("rule_id", ["O2", "R1", "R2", "R3", "R4", "R5", "R6", "E1", "I1"])
def test_parity_fails_without_the_rule(rule_id, session, reference, monkeypatch):
    monkeypatch.setitem(rules.ALL, rule_id, replace(rules.ALL[rule_id], run=lambda *_: None))
    assert [s.id for s in OPEN if compare(s, session, reference)]
