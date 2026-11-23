import pytest

from legacy_parity.core.models import AcctgTrans, InvoiceItem, ShipmentReceipt

from legacy_parity_app.safety.errors import Blocked, Held, Problem
from legacy_parity_app.safety.holds import pending_holds, reject, release
from legacy_parity_app.safety.models import Hold

from .helpers import D, invoices, item, line, received, rows, shipped, status


def big_order(guard, total="5000"):
    """One line of GZ-1000 at 20 per unit, or 1 unit at `total` when it isn't a multiple of 20."""
    if D(total) % 20 == 0:
        return guard.create_order([line(quantity=str(D(total) / 20), price="20")])
    return guard.create_order([line(quantity="1", price=total)])


def held(action):
    with pytest.raises(Held) as e:
        action()
    return e.value


def release_as(guard, hold_id, approver="approver"):
    return release(guard.session, guard.reference, guard.settings, hold_id, approver)


def invoiced(guard):
    o = shipped(guard)
    guard.receive(o, "00001", D("10"))
    return o, invoices(guard, o)[0].id


def test_s5_holds_an_approval_at_the_limit(guard):
    o = big_order(guard, "5000")
    e = held(lambda: guard.approve_order(o))
    assert e.code == "APPROVAL_LIMIT"
    assert e.details["limit"] == "5000" and e.details["grand_total"] == "5000.00"
    assert isinstance(e.details["hold_id"], int)
    assert status(guard, o) == "ORDER_CREATED"


def test_s5_allows_just_below(guard):
    o = big_order(guard, "4999.99")
    guard.approve_order(o)
    assert status(guard, o) == "ORDER_APPROVED"


def test_s2_holds_a_receipt_at_another_cost(guard):
    o = shipped(guard)
    before = len(rows(guard, AcctgTrans))
    e = held(lambda: guard.receive(o, "00001", D("10"), D("25")))
    assert e.code == "PRICE_CHANGE_NEEDS_APPROVAL"
    assert e.details | {"hold_id": 0} == {"line": "00001", "order_price": "20", "requested_price": "25", "hold_id": 0}
    assert rows(guard, ShipmentReceipt) == [] and len(rows(guard, AcctgTrans)) == before


def test_s2_holds_an_invoice_price_edit(guard):
    o, invoice = invoiced(guard)
    e = held(lambda: guard.edit_invoice_item(invoice, "00001", D("25")))
    assert e.code == "PRICE_CHANGE_NEEDS_APPROVAL"
    assert rows(guard, InvoiceItem, invoice_id=invoice)[0].amount == D("20")


def test_s2_allows_the_order_price(guard):
    o = shipped(guard)
    guard.receive(o, "00001", D("10"), D("20.000"))
    assert received(guard, o) == D("10")


def test_s2_allows_editing_to_the_order_price(guard):
    o, invoice = invoiced(guard)
    guard.edit_invoice_item(invoice, "00001", D("20"))
    assert pending_holds(guard.session) == []


def test_repeat_while_pending_returns_the_same_hold(guard):
    o = big_order(guard)
    first = held(lambda: guard.approve_order(o))
    second = held(lambda: guard.approve_order(o))
    [pending] = pending_holds(guard.session)
    assert first.details["hold_id"] == second.details["hold_id"] == pending.id


def test_different_arguments_are_different_holds(guard):
    o = shipped(guard)
    held(lambda: guard.receive(o, "00001", D("5"), D("25")))
    held(lambda: guard.receive(o, "00001", D("4"), D("25")))
    assert len(pending_holds(guard.session, o)) == 2


def test_release_runs_the_action_once(guard):
    o = big_order(guard)
    hold_id = held(lambda: guard.approve_order(o)).details["hold_id"]
    assert release_as(guard, hold_id) == {"id": None}
    assert status(guard, o) == "ORDER_APPROVED"
    [hold] = rows(guard, Hold, id=hold_id)
    assert (hold.status, hold.decided_by, hold.requested_by) == ("released", "approver", "agent")
    assert pending_holds(guard.session) == []


def test_release_of_a_receipt_changes_the_price_as_ofbiz_does(guard):
    o = shipped(guard)
    hold_id = held(lambda: guard.receive(o, "00001", D("10"), D("25"))).details["hold_id"]
    result = release_as(guard, hold_id)
    assert result["id"] == rows(guard, ShipmentReceipt)[0].id
    assert item(guard, o).unit_price == D("25")


def test_release_still_runs_other_rules(guard):
    o = shipped(guard)
    hold_id = held(lambda: guard.receive(o, "00001", D("6"), D("25"))).details["hold_id"]
    guard.receive(o, "00001", D("6"))
    with pytest.raises(Blocked, match="OVER_RECEIPT"):
        release_as(guard, hold_id)
    [hold] = rows(guard, Hold, id=hold_id)
    assert hold.status == "pending"


def test_reject_leaves_the_order_alone(guard):
    o = big_order(guard)
    hold_id = held(lambda: guard.approve_order(o)).details["hold_id"]
    reject(guard.session, hold_id, "approver")
    assert status(guard, o) == "ORDER_CREATED"
    [hold] = rows(guard, Hold, id=hold_id)
    assert (hold.status, hold.decided_by) == ("rejected", "approver")


def test_release_twice_refused(guard):
    o = big_order(guard)
    hold_id = held(lambda: guard.approve_order(o)).details["hold_id"]
    release_as(guard, hold_id)
    with pytest.raises(Problem, match="HOLD_NOT_PENDING"):
        release_as(guard, hold_id)
    with pytest.raises(Problem, match="HOLD_NOT_PENDING"):
        reject(guard.session, hold_id, "approver")


def test_unknown_hold(guard):
    with pytest.raises(Problem, match="NOT_FOUND"):
        release_as(guard, 999999)


def test_after_a_rejection_the_same_request_holds_again(guard):
    o = big_order(guard)
    first = held(lambda: guard.approve_order(o)).details["hold_id"]
    reject(guard.session, first, "approver")
    assert held(lambda: guard.approve_order(o)).details["hold_id"] != first
