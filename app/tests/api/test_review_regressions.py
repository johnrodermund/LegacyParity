"""Cases the branch review found, each reproduced against the real database."""

import threading
import time

import pytest
from sqlalchemy import text

from .conftest import APPROVER, ORDER, get, make_client, new_order, patch, post, shipped_order

VENDOR = {"vendor_reference": "V", "lines": [{"line": "00001", "quantity": "10", "unit_price": "20"}]}


def invoiced(api):
    o = shipped_order(api)
    received = post(api, f"/orders/{o}/receipts", {"line": "00001", "quantity": "10"})
    return o, received.json()["data"]["invoices"][0]["id"]


def trace(api, o):
    return get(api, f"/orders/{o}/trace").json()["data"]["requests"]


# S7 counts refusals only until the order changes


def test_ready_after_fixing_the_cause_is_not_a_repeated_refusal(api):
    o, invoice = invoiced(api)
    assert [post(api, f"/invoices/{invoice}/ready").json()["error"]["code"] for _ in range(2)] == ["MATCH_REQUIRED"] * 2
    post(api, f"/orders/{o}/vendor-invoices", VENDOR)
    assert post(api, f"/invoices/{invoice}/match").status_code == 200
    ready = post(api, f"/invoices/{invoice}/ready")
    assert ready.status_code == 200 and ready.json()["data"]["status"] == "INVOICE_READY"


def test_match_after_recording_the_bill_is_not_a_repeated_refusal(api):
    o, invoice = invoiced(api)
    for _ in range(2):
        assert post(api, f"/invoices/{invoice}/match").json()["error"]["code"] == "VENDOR_INVOICE_REQUIRED"
    post(api, f"/orders/{o}/vendor-invoices", VENDOR)
    assert post(api, f"/invoices/{invoice}/match").status_code == 200


def test_unchanged_state_still_stops_the_third_try(api):
    o, invoice = invoiced(api)
    codes = [post(api, f"/invoices/{invoice}/ready").json()["error"]["code"] for _ in range(3)]
    assert codes == ["MATCH_REQUIRED", "MATCH_REQUIRED", "REPEATED_REFUSAL"]


# The trace's ledger


def test_a_released_receipt_shows_its_ledger_in_the_trace(api):
    o = shipped_order(api)
    hold_id = post(api, f"/orders/{o}/receipts", {"line": "00001", "quantity": "10", "unit_cost": "25"}).json()["error"][
        "details"
    ]["hold_id"]
    post(api, f"/holds/{hold_id}/release", token=APPROVER)
    last = trace(api, o)[-1]
    assert last["path"] == f"/holds/{hold_id}/release" and len(last["ledger"]) == 1


def waiting(connection):
    query = "SELECT count(*) FROM pg_stat_activity WHERE wait_event_type = 'Lock' AND datname = current_database()"
    count = connection.execute(text(query)).scalar()
    connection.rollback()
    return count


def test_concurrent_receipts_each_show_only_their_own_ledger(api, engine, reference):
    o = shipped_order(api)

    def send(quantity):
        with make_client(engine, reference) as client:
            post(client, f"/orders/{o}/receipts", {"line": "00001", "quantity": quantity})

    with engine.connect() as blocker, engine.connect() as watcher:
        lock = blocker.begin()
        blocker.execute(text("SELECT id FROM order_header WHERE id = :id FOR UPDATE"), {"id": o})
        threads = [threading.Thread(target=send, args=(q,)) for q in ("4", "6")]
        for thread in threads:
            thread.start()
        deadline = time.monotonic() + 10
        while waiting(watcher) < 2 and time.monotonic() < deadline:
            time.sleep(0.05)
        lock.rollback()
        for thread in threads:
            thread.join(20)

    receipts = [e for e in trace(api, o) if e["path"].endswith("/receipts")]
    assert [len(e["ledger"]) for e in receipts] == [1, 1]
    assert receipts[0]["ledger"] != receipts[1]["ledger"]


# Values the core would round or can't store are refused


@pytest.mark.parametrize(
    "line",
    [{"unit_price": "20.0004"}, {"quantity": "1.0000004"}, {"quantity": "1e30"}, {"unit_price": "1e20"}],
)
def test_order_values_that_would_be_rounded_are_refused(api, line):
    response = post(api, "/orders", {"lines": [ORDER["lines"][0] | line]})
    assert response.status_code == 422 and response.json()["error"]["code"] == "INVALID_REQUEST"


def test_edit_amount_that_would_be_rounded_is_refused(api):
    o, invoice = invoiced(api)
    assert patch(api, f"/invoices/{invoice}/items/00001", {"amount": "20.0001"}).status_code == 422


def test_receipt_cost_that_would_be_rounded_is_refused(api):
    o = shipped_order(api)
    response = post(api, f"/orders/{o}/receipts", {"line": "00001", "quantity": "10", "unit_cost": "20.0000001"})
    assert response.status_code == 422


# A dry run never points at a hold that doesn't exist


def test_dry_run_hold_names_no_hold(api):
    o = new_order(api, {"lines": [ORDER["lines"][0] | {"quantity": "250"}]})
    response = post(api, f"/orders/{o}/approve?dry_run=true", key=None)
    body = response.json()
    assert response.status_code == 202 and body["error"]["code"] == "APPROVAL_LIMIT"
    assert "hold_id" not in body["error"]["details"] and body["data"] == {"dry_run": True}
    assert all("hold" not in step or "would" in step for step in body["error"]["next_steps"])


def test_dry_run_refusal_is_marked(api):
    o = shipped_order(api)
    response = post(api, f"/orders/{o}/receipts?dry_run=true", {"line": "00001", "quantity": "11"}, key=None)
    assert response.status_code == 409 and response.json()["data"] == {"dry_run": True}
