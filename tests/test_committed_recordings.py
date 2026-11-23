import json
from decimal import Decimal
from pathlib import Path

from legacy_parity.recordings import load
from legacy_parity.scenarios import input_hash, load_scenarios

ROOT = Path(__file__).parent.parent
RECORDINGS = ROOT / "recordings"


def test_committed_set_matches_scenarios():
    s = load_scenarios(ROOT / "scenarios")
    assert set(load(RECORDINGS)) == {x.id for x in s if not x.holdout}
    assert {p.stem for p in (RECORDINGS / "holdout").glob("*.sealed")} == {x.id for x in s if x.holdout}
    marker = RECORDINGS / "HOLDOUT_OPENED"
    if marker.exists():  # opened once, after the core was frozen
        assert {"commit", "tag", "code", "date", "first"} <= json.loads(marker.read_text(encoding="utf-8")).keys()


def test_recordings_were_made_from_these_scenarios():
    inputs = json.loads((RECORDINGS / "inputs.json").read_text(encoding="utf-8"))
    assert inputs == {s.id: input_hash(s) for s in load_scenarios(ROOT / "scenarios")}


def test_every_recorded_transaction_balances():
    recordings = load(RECORDINGS)
    assert recordings
    for id_, steps in recordings.items():
        for t in (t for step in steps for t in step["ledger"]):
            d = sum(Decimal(e["amount"]) for e in t["entries"] if e["debitCreditFlag"] == "D")
            c = sum(Decimal(e["amount"]) for e in t["entries"] if e["debitCreditFlag"] == "C")
            assert d == c, f"{id_}: {t['acctgTransTypeId']}"
