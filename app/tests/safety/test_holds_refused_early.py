"""A hold is only for an action that would run once released: what the core would refuse is refused now."""

import pytest

from legacy_parity_app.safety.errors import Held, Problem
from legacy_parity_app.safety.holds import pending_holds, release
from legacy_parity_app.safety.matching import VendorLine

from .helpers import D, invoices, line, shipped, status


def test_an_edit_of_a_ready_invoice_is_refused_not_held(guard):
    o = shipped(guard)
    guard.receive(o, "00001", D("10"))
    invoice = invoices(guard, o)[0].id
    guard.record_vendor_invoice(o, "V", [VendorLine("00001", D("10"), D("20"))])
    guard.match(invoice)
    guard.set_invoice_status(invoice, "INVOICE_READY")
    with pytest.raises(Problem) as e:
        guard.edit_invoice_item(invoice, "00001", D("25"))
    assert type(e.value) is Problem and e.value.code == "INVOICE_NOT_IN_PROCESS"
    assert pending_holds(guard.session) == []


def test_approving_an_approved_order_is_not_held_again(guard):
    o = guard.create_order([line(quantity="250")])
    with pytest.raises(Held) as e:
        guard.approve_order(o)
    release(guard.session, guard.reference, guard.settings, e.value.details["hold_id"], "approver")
    guard.approve_order(o)  # no effect, as the core: accepted
    assert status(guard, o) == "ORDER_APPROVED" and pending_holds(guard.session) == []


def test_a_cost_the_core_cannot_store_is_refused_not_held(guard):
    o = shipped(guard)
    with pytest.raises(Problem) as e:
        guard.receive(o, "00001", D("10"), D("1000000000000"))
    assert type(e.value) is Problem and e.value.code == "NOT_SUPPORTED"
    assert pending_holds(guard.session) == []


def test_a_held_action_still_leaves_nothing_of_the_rehearsal(guard):
    o = shipped(guard)
    with pytest.raises(Held):
        guard.receive(o, "00001", D("10"), D("25"))
    assert invoices(guard, o) == [] and status(guard, o) == "ORDER_APPROVED"
