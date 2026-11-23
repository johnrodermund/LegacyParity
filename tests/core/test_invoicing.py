import pytest

from legacy_parity.core.errors import NotRecorded, Refused
from legacy_parity.core.models import AcctgTrans, AcctgTransEntry, Invoice, InvoiceItem

from .helpers import D, ledger, line, one, receive, rows, shipped


def invoiced(core, *receipts, lines=()):
    """An order received in full, with its invoice in process. Receipts are (quantity, cost)."""
    o, s = shipped(core, *lines)
    for quantity, cost in receipts or [("10", "20")]:
        receive(core, o, s, quantity, cost)
    return one(core, Invoice).id


def ready(core, invoice):
    core.set_invoice_status(invoice, "INVOICE_READY")


def postings(core):
    """Entries of the invoice transactions: flag, type, account, amount."""
    return [
        [(e.flag, e.gl_account_type_id, e.gl_account_id, e.amount) for e in rows(core, AcctgTransEntry, trans_id=t.id)]
        for t in rows(core, AcctgTrans, type_id="PURCHASE_INVOICE")
    ]


def debit(amount):
    return ("D", None, "214000", D(amount))


def variance(flag, amount):
    return (flag, "PURCHASE_PRICE_VAR", "214000", D(amount))


def payable(amount):
    return ("C", "ACCOUNTS_PAYABLE", "210000", D(amount))


def test_ready_posts_payable(core):
    ready(core, invoiced(core))
    assert one(core, Invoice).status_id == "INVOICE_READY"
    assert postings(core) == [[debit("200.00"), payable("200.00")]]
    assert len(ledger(core)) == 2  # the receipt's and this one


def test_ready_twice_posts_once(core):
    invoice = invoiced(core)
    ready(core, invoice)
    ready(core, invoice)
    assert len(postings(core)) == 1


def test_edit_up_posts_variance(core):
    invoice = invoiced(core)
    core.edit_invoice_item(invoice, "00001", D("25"))
    assert one(core, InvoiceItem).amount == D("25")
    ready(core, invoice)
    assert postings(core) == [[variance("D", "50.00"), debit("200.00"), payable("250.00")]]


def test_edit_posts_nothing_by_itself(core):
    invoice = invoiced(core)
    core.edit_invoice_item(invoice, "00001", D("25"))
    assert postings(core) == []


def test_receipt_cost_up_posts_variance_credit(core):
    ready(core, invoiced(core, ("10", "25")))
    assert postings(core) == [[variance("C", "50.00"), debit("250.00"), payable("200.00")]]


def test_receipt_cost_down_posts_variance_debit(core):
    ready(core, invoiced(core, ("10", "18")))
    assert postings(core) == [[variance("D", "20.00"), debit("180.00"), payable("200.00")]]


def test_one_debit_per_invoice_item(core):
    ready(core, invoiced(core, ("4", "20"), ("6", "20")))
    assert postings(core) == [[debit("80.00"), debit("120.00"), payable("200.00")]]


def test_rounded_once_at_the_column(core):
    ready(core, invoiced(core, ("3", "33.333"), lines=[line(quantity="3", price="33.333")]))
    assert postings(core) == [[debit("100.00"), payable("100.00")]]


def test_edit_after_ready_refused(core):
    invoice = invoiced(core)
    ready(core, invoice)
    with pytest.raises(Refused, match="^INVOICE_NOT_IN_PROCESS"):
        core.edit_invoice_item(invoice, "00001", D("25"))
    assert one(core, InvoiceItem).amount == D("20")


def test_edit_rounds_to_three_decimals(core):
    invoice = invoiced(core)
    core.edit_invoice_item(invoice, "00001", D("33.3335"))
    assert one(core, InvoiceItem).amount == D("33.334")


def test_float_amount_rejected(core):
    invoice = invoiced(core)
    with pytest.raises(TypeError):
        core.edit_invoice_item(invoice, "00001", 25.0)


def test_invalid_change_refused(core):
    invoice = invoiced(core)
    ready(core, invoice)
    with pytest.raises(Refused, match="^INVALID_STATUS_CHANGE"):
        core.set_invoice_status(invoice, "INVOICE_IN_PROCESS")
    assert one(core, Invoice).status_id == "INVOICE_READY"


@pytest.mark.parametrize("status", ["INVOICE_CANCELLED", "INVOICE_APPROVED", "INVOICE_SENT"])
def test_other_allowed_changes_are_not_recorded(core, status):
    invoice = invoiced(core)
    with pytest.raises(NotRecorded, match=status):
        core.set_invoice_status(invoice, status)
    assert one(core, Invoice).status_id == "INVOICE_IN_PROCESS"


def test_paying_is_not_recorded(core):
    invoice = invoiced(core)
    ready(core, invoice)
    with pytest.raises(NotRecorded, match="INVOICE_PAID"):
        core.set_invoice_status(invoice, "INVOICE_PAID")


@pytest.mark.parametrize("old", ["INVOICE_PAID", "INVOICE_RECEIVED"])
def test_back_to_ready_posts_only_if_it_was_not_paid(core, old):
    invoice = invoiced(core)
    one(core, Invoice).status_id = old
    ready(core, invoice)
    assert len(postings(core)) == (0 if old == "INVOICE_PAID" else 1)


def test_unknown_invoice_or_item_refused(core):
    invoice = invoiced(core)
    for action in (
        lambda: ready(core, 999999),
        lambda: core.edit_invoice_item(999999, "00001", D("25")),
        lambda: core.edit_invoice_item(invoice, "00009", D("25")),
    ):
        with pytest.raises(Refused, match="^NOT_FOUND"):
            action()


def test_lines_that_do_not_add_up_are_not_posted(core):
    lines = [line(f"0000{n}", quantity="1", price="33.333") for n in (1, 2, 3)]
    o, s = shipped(core, *lines)
    for n in (1, 2, 3):
        receive(core, o, s, "1", "33.333", seq=f"0000{n}")
    with pytest.raises(NotRecorded, match="99.99.*100.00"):
        ready(core, one(core, Invoice).id)
    assert one(core, Invoice).status_id == "INVOICE_IN_PROCESS"
    assert postings(core) == []


def test_amount_too_large_to_store_is_not_recorded(core):
    invoice = invoiced(core)
    with pytest.raises(NotRecorded):
        core.edit_invoice_item(invoice, "00001", D("1000000000000000"))
