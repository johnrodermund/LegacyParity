from decimal import Decimal
from pathlib import Path

from legacy_parity.recordings import load
from legacy_parity.scenarios import load_scenarios

ROOT = Path(__file__).parent.parent
RECORDINGS = ROOT / "recordings"


def test_committed_set_matches_scenarios():
    s = load_scenarios(ROOT / "scenarios")
    assert set(load(RECORDINGS)) == {x.id for x in s if not x.holdout}
    assert {p.stem for p in (RECORDINGS / "holdout").glob("*.sealed")} == {x.id for x in s if x.holdout}
    assert not (RECORDINGS / "HOLDOUT_OPENED").exists()


def test_every_recorded_transaction_balances():
    recordings = load(RECORDINGS)
    assert recordings
    for id_, steps in recordings.items():
        for t in (t for step in steps for t in step["ledger"]):
            d = sum(Decimal(e["amount"]) for e in t["entries"] if e["debitCreditFlag"] == "D")
            c = sum(Decimal(e["amount"]) for e in t["entries"] if e["debitCreditFlag"] == "C")
            assert d == c, f"{id_}: {t['acctgTransTypeId']}"
