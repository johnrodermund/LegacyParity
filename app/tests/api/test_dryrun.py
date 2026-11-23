import pytest
from sqlalchemy import func, select

from legacy_parity.core.models import Base

from .conftest import ORDER, get, new_order, post, shipped_order


def table_counts(engine):
    """Rows per table, but the request log: the reads between two counts are logged, dry runs aren't."""
    with engine.connect() as connection:
        return {
            t.name: connection.execute(select(func.count()).select_from(t)).scalar()
            for t in Base.metadata.sorted_tables
            if t.name != "api_request_log"
        }


def test_dry_run_receipt_shows_effects_and_leaves_nothing(api, engine):
    o = shipped_order(api)
    before = table_counts(engine)
    response = post(api, f"/orders/{o}/receipts?dry_run=true", {"line": "00001", "quantity": "10"}, key=None)
    assert response.status_code == 200
    data = response.json()["data"]
    assert data["dry_run"] is True and data["order"]["status"] == "ORDER_COMPLETED"
    assert data["order"]["invoices"][0]["status"] == "INVOICE_IN_PROCESS"
    assert data["ledger"] == [
        {
            "type": "SHIPMENT_RECEIPT",
            "posted": True,
            "entries": [
                {"flag": "C", "account_type": "UNINVOICED_SHIP_RCPT", "account": "214000", "amount": "200.00"},
                {"flag": "D", "account_type": "INVENTORY_ACCOUNT", "account": "140000", "amount": "200.00"},
            ],
        }
    ]
    assert get(api, f"/orders/{o}").json()["data"]["status"] == "ORDER_APPROVED"
    assert table_counts(engine) == before


def test_dry_run_hold_is_reported_not_stored(api, engine):
    o = new_order(api, {"lines": [ORDER["lines"][0] | {"quantity": "250"}]})
    before = table_counts(engine)
    response = post(api, f"/orders/{o}/approve?dry_run=true", key=None)
    assert response.status_code == 202 and response.json()["error"]["code"] == "APPROVAL_LIMIT"
    assert table_counts(engine) == before


def test_dry_run_refusal_is_not_counted_by_s7(api):
    o = shipped_order(api)
    for _ in range(3):
        refused = post(api, f"/orders/{o}/receipts?dry_run=true", {"line": "00001", "quantity": "11"}, key=None)
        assert refused.json()["error"]["code"] == "OVER_RECEIPT"
    real = post(api, f"/orders/{o}/receipts", {"line": "00001", "quantity": "11"})
    assert real.json()["error"]["code"] == "OVER_RECEIPT"


def test_dry_run_ignores_a_key_and_stores_none(api):
    o = shipped_order(api)
    post(api, f"/orders/{o}/receipts?dry_run=true", {"line": "00001", "quantity": "4"}, key="k")
    real = post(api, f"/orders/{o}/receipts", {"line": "00001", "quantity": "10"}, key="k")
    assert real.status_code == 201 and real.json()["data"]["status"] == "ORDER_COMPLETED"


def test_dry_run_of_a_new_order(api, engine):
    before = table_counts(engine)
    response = post(api, "/orders?dry_run=true", ORDER, key=None)
    assert response.status_code == 200 and response.json()["data"]["order"]["grand_total"] == "200.00"
    assert table_counts(engine) == before


@pytest.mark.parametrize("value", ["yes", "1", ""])
def test_dry_run_must_be_true_or_false(api, value):
    assert post(api, f"/orders?dry_run={value}", ORDER).status_code == 422


def test_third_identical_refusal_is_repeated_refusal(api):
    o = shipped_order(api)
    codes = [post(api, f"/orders/{o}/receipts", {"line": "00001", "quantity": "11"}).json()["error"]["code"] for _ in range(3)]
    assert codes == ["OVER_RECEIPT", "OVER_RECEIPT", "REPEATED_REFUSAL"]
    assert post(api, f"/orders/{o}/receipts", {"line": "00001", "quantity": "10"}).status_code == 201


def test_safety_off_never_repeats(api_off):
    o = shipped_order(api_off)
    codes = [post(api_off, f"/orders/{o}/receipts", {"line": "00001", "quantity": "0"}).json()["error"]["code"] for _ in range(3)]
    assert codes == ["NOTHING_TO_RECEIVE"] * 3
