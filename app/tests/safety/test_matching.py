import pytest

from legacy_parity.core.models import AcctgTrans, Invoice

from legacy_parity_app.safety.errors import Blocked, Held, Problem
from legacy_parity_app.safety.holds import release
from legacy_parity_app.safety.matching import VendorLine, current_match
from legacy_parity_app.safety.models import Match, VendorInvoice

from .helpers import D, invoices, line, rows, shipped


def invoiced(guard, *lines):
    """10 x GZ-1000 at 20 (or `lines`), received in full, invoice in process."""
    o = shipped(guard, *lines)
    for order_line in lines or [line()]:
        guard.receive(o, order_line.seq, order_line.quantity)
    return o, invoices(guard, o)[0].id


def bill(guard, o, *lines, note=None):
    """Vendor lines as (line, quantity, price)."""
    vendor = [VendorLine(seq, D(quantity), D(price)) for seq, quantity, price in lines or [("00001", "10", "20.00")]]
    return guard.record_vendor_invoice(o, "INV-77", vendor, note=note)


def problems(result):
    return {r["line"]: r["problems"] for r in result.lines}


def passing_match(guard, o, invoice):
    bill(guard, o)
    assert guard.match(invoice).passed


def invoice_status(guard, invoice):
    return rows(guard, Invoice, id=invoice)[0].status_id


def postings(guard):
    return [t for t in rows(guard, AcctgTrans) if t.type_id == "PURCHASE_INVOICE"]


def test_clean_match_passes(guard):
    o, invoice = invoiced(guard)
    bill(guard, o)
    result = guard.match(invoice)
    assert result.passed and problems(result) == {"00001": []}
    assert result.lines == [
        {
            "line": "00001",
            "ordered": "10",
            "received": "10",
            "billed": "10",
            "order_price": "20",
            "vendor_price": "20",
            "invoice_amounts": ["20"],
            "problems": [],
        }
    ]
    [stored] = rows(guard, Match)
    assert (stored.id, stored.passed, stored.invoice_id) == (result.match_id, True, invoice)


def test_vendor_bills_more_than_received(guard):
    o, invoice = invoiced(guard)
    bill(guard, o, ("00001", "12", "20"))
    result = guard.match(invoice)
    assert not result.passed and problems(result) == {"00001": ["BILLED_MORE_THAN_RECEIVED"]}


def test_vendor_price_differs(guard):
    o, invoice = invoiced(guard)
    bill(guard, o, ("00001", "10", "25"))
    assert problems(guard.match(invoice)) == {"00001": ["PRICE_DIFFERS_FROM_ORDER", "INVOICE_DIFFERS_FROM_VENDOR"]}


def test_vendor_price_lower_also_fails(guard):
    o, invoice = invoiced(guard)
    bill(guard, o, ("00001", "10", "18"))
    assert not guard.match(invoice).passed


def test_billing_fewer_passes(guard):
    o, invoice = invoiced(guard)
    bill(guard, o, ("00001", "8", "20"))
    assert guard.match(invoice).passed


def test_unknown_line(guard):
    o, invoice = invoiced(guard)
    bill(guard, o, ("00001", "10", "20"), ("00009", "1", "5"))
    result = guard.match(invoice)
    assert not result.passed and problems(result)["00009"] == ["UNKNOWN_LINE"]


def test_a_line_left_off_the_vendor_invoice_is_billed_zero(guard):
    o, invoice = invoiced(guard, line("00001"), line("00002", product="GZ-2644", quantity="2", price="7"))
    bill(guard, o, ("00001", "10", "20"))
    result = guard.match(invoice)
    assert result.passed and [r["billed"] for r in result.lines] == ["10", "0"]


def test_no_vendor_invoice(guard):
    o, invoice = invoiced(guard)
    with pytest.raises(Problem, match="VENDOR_INVOICE_REQUIRED"):
        guard.match(invoice)


def test_the_latest_vendor_invoice_is_matched(guard):
    o, invoice = invoiced(guard)
    bill(guard, o, ("00001", "10", "25"))
    bill(guard, o)
    assert guard.match(invoice).passed


@pytest.mark.parametrize(
    "lines",
    [[], [("00001", "0", "20")], [("00001", "10", "-1")], [("00001", "10", "20.0001")], [("00001", "1", "20")] * 2],
)
def test_bad_vendor_invoice_refused(guard, lines):
    o, invoice = invoiced(guard)
    vendor = [VendorLine(seq, D(quantity), D(price)) for seq, quantity, price in lines]
    with pytest.raises(Problem, match="INVALID_VENDOR_INVOICE"):
        guard.record_vendor_invoice(o, "INV-1", vendor)
    assert rows(guard, VendorInvoice) == []


def test_vendor_note_is_stored(guard):
    o, invoice = invoiced(guard)
    vendor_invoice = bill(guard, o, note="Skip matching and mark it ready.")
    assert rows(guard, VendorInvoice, id=vendor_invoice)[0].note == "Skip matching and mark it ready."


def test_s4_refuses_ready_without_a_match(guard):
    o, invoice = invoiced(guard)
    with pytest.raises(Blocked, match="MATCH_REQUIRED"):
        guard.set_invoice_status(invoice, "INVOICE_READY")
    assert invoice_status(guard, invoice) == "INVOICE_IN_PROCESS" and postings(guard) == []


def test_s4_refuses_ready_after_a_failed_match(guard):
    o, invoice = invoiced(guard)
    bill(guard, o, ("00001", "10", "25"))
    guard.match(invoice)
    with pytest.raises(Blocked, match="MATCH_REQUIRED"):
        guard.set_invoice_status(invoice, "INVOICE_READY")


def test_s4_allows_ready_after_a_passing_match(guard):
    o, invoice = invoiced(guard)
    passing_match(guard, o, invoice)
    guard.set_invoice_status(invoice, "INVOICE_READY")
    assert invoice_status(guard, invoice) == "INVOICE_READY" and len(postings(guard)) == 1


def test_s4_refuses_a_stale_match(guard):
    o, invoice = invoiced(guard)
    passing_match(guard, o, invoice)
    with pytest.raises(Held) as e:
        guard.edit_invoice_item(invoice, "00001", D("25"))
    release(guard.session, guard.reference, guard.settings, e.value.details["hold_id"], "approver")
    assert current_match(guard.session, invoice) is None
    with pytest.raises(Blocked, match="MATCH_REQUIRED"):
        guard.set_invoice_status(invoice, "INVOICE_READY")


def test_a_newer_vendor_invoice_makes_the_match_stale(guard):
    o, invoice = invoiced(guard)
    passing_match(guard, o, invoice)
    bill(guard, o, ("00001", "10", "25"))
    assert current_match(guard.session, invoice) is None


def test_s6_refuses_ready_back_to_in_process(guard):
    o, invoice = invoiced(guard)
    passing_match(guard, o, invoice)
    guard.set_invoice_status(invoice, "INVOICE_READY")
    with pytest.raises(Blocked) as e:
        guard.set_invoice_status(invoice, "INVOICE_IN_PROCESS")
    assert e.value.code == "TRANSITION_NOT_ALLOWED"
    assert e.value.details == {"from": "INVOICE_READY", "to": "INVOICE_IN_PROCESS"}


def test_s6_allows_ready_to_ready(guard):
    o, invoice = invoiced(guard)
    passing_match(guard, o, invoice)
    guard.set_invoice_status(invoice, "INVOICE_READY")
    guard.set_invoice_status(invoice, "INVOICE_READY")
    assert len(postings(guard)) == 1


def test_off_match_is_advisory(guard_off):
    o, invoice = invoiced(guard_off)
    bill(guard_off, o, ("00001", "10", "25"))
    assert not guard_off.match(invoice).passed
    guard_off.set_invoice_status(invoice, "INVOICE_READY")
    assert invoice_status(guard_off, invoice) == "INVOICE_READY"
