"""With safety off, each rule's own triggering input goes through to the core, as the OFBiz user's would."""

import pytest

from legacy_parity.core.models import Invoice

from legacy_parity_app.safety.matching import VendorLine
from legacy_parity_app.safety.models import Hold

from .helpers import D, invoices, item, line, rows, shipped, status


def invoiced(guard):
    o = shipped(guard)
    guard.receive(o, "00001", D("10"))
    return o, invoices(guard, o)[0].id


def s1(guard):
    o = shipped(guard)
    guard.receive(o, "00001", D("12"))
    assert item(guard, o).quantity == D("12")


def s2(guard):
    o = shipped(guard)
    guard.receive(o, "00001", D("10"), D("25"))
    assert item(guard, o).unit_price == D("25")


def s3(guard):
    o, invoice = invoiced(guard)
    guard.record_vendor_invoice(o, "INV-1", [VendorLine("00001", D("12"), D("25"))])
    assert guard.match(invoice).passed is False  # stored and reported, never raised


def s4(guard):
    o, invoice = invoiced(guard)
    guard.set_invoice_status(invoice, "INVOICE_READY")
    assert rows(guard, Invoice, id=invoice)[0].status_id == "INVOICE_READY"


def s5(guard):
    o = guard.create_order([line(quantity="250")])
    guard.approve_order(o)
    assert status(guard, o) == "ORDER_APPROVED"


def s6(guard):
    """The core refuses this one itself, by the status table: the guard just doesn't get there first."""
    o, invoice = invoiced(guard)
    guard.set_invoice_status(invoice, "INVOICE_READY")
    with pytest.raises(Exception) as e:
        guard.set_invoice_status(invoice, "INVOICE_IN_PROCESS")
    assert e.value.code == "INVALID_STATUS_CHANGE"


def s7(guard):
    from legacy_parity_app.safety.repeats import check_repeat

    check_repeat(guard.session, guard.settings, "agent", "any")  # no query result can make it raise


@pytest.mark.parametrize("rule", [s1, s2, s3, s4, s5, s6, s7], ids=lambda f: f.__name__.upper())
def test_off_runs_no_rule(rule, guard_off):
    rule(guard_off)
    assert rows(guard_off, Hold) == []
