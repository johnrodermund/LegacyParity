from dataclasses import replace

import pytest
from sqlalchemy import select

from legacy_parity.core.errors import NotRecorded
from legacy_parity.core.ledger import Entry, account, post
from legacy_parity.core.models import AcctgTrans, AcctgTransEntry

from .helpers import D


def stored(session, trans):
    entries = session.scalars(select(AcctgTransEntry).filter_by(trans_id=trans.id).order_by(AcctgTransEntry.seq))
    return [(e.flag, e.gl_account_type_id, e.gl_account_id, e.amount) for e in entries]


def test_variance_debit_ignores_its_own_default(reference):  # A1, the traced override
    r = replace(reference, gl_default=reference.gl_default | {"PURCHASE_PRICE_VAR": "515000"})
    assert account(r, "PURCHASE_INVOICE", Entry("D", "PURCHASE_PRICE_VAR", D("50"), "GZ-1000")) == "214000"
    assert account(r, "PURCHASE_INVOICE", Entry("C", "PURCHASE_PRICE_VAR", D("50"), "GZ-1000")) == "515000"


def test_invoice_item_debit_uses_the_item_type_account(reference):
    r = replace(reference, invoice_item_gl=reference.invoice_item_gl | {"PINV_FPROD_ITEM": "515000"})
    assert account(r, "PURCHASE_INVOICE", Entry("D", "PINV_FPROD_ITEM", D("50"), "GZ-1000")) == "515000"


def test_type_without_an_account_is_not_recorded(reference):
    with pytest.raises(NotRecorded, match="PURCHASE_PRICE_VAR"):
        account(reference, "PURCHASE_INVOICE", Entry("C", "PURCHASE_PRICE_VAR", D("50"), "GZ-1000"))


def test_negative_debit_is_stored_as_credit_on_the_debit_account(session, reference):
    trans = post(
        session,
        reference,
        "PURCHASE_INVOICE",
        [
            Entry("D", "PURCHASE_PRICE_VAR", D("-50"), "GZ-1000"),
            Entry("D", "PINV_FPROD_ITEM", D("250"), "GZ-1000"),
            Entry("C", "ACCOUNTS_PAYABLE", D("200")),
        ],
    )
    assert stored(session, trans) == [
        ("C", "PURCHASE_PRICE_VAR", "214000", D("50.00")),
        ("D", None, "214000", D("250.00")),
        ("C", "ACCOUNTS_PAYABLE", "210000", D("200.00")),
    ]
    assert (trans.type_id, trans.is_posted) == ("PURCHASE_INVOICE", True)


def test_amount_rounds_to_ledger_scale_then_to_the_column(session, reference):
    entries = [Entry(f, t, D("0.00495")) for f, t in (("C", "UNINVOICED_SHIP_RCPT"), ("D", "INVENTORY_ACCOUNT"))]
    assert [e[3] for e in stored(session, post(session, reference, "SHIPMENT_RECEIPT", entries))] == [D("0.01")] * 2


def test_zero_entry_is_kept(session, reference):
    entries = [Entry("D", "INVENTORY_ACCOUNT", D("0")), Entry("C", "UNINVOICED_SHIP_RCPT", D("0"))]
    assert len(stored(session, post(session, reference, "SHIPMENT_RECEIPT", entries))) == 2


def test_unbalanced_post_is_not_recorded_and_leaves_nothing(session, reference):
    entries = [Entry("D", "INVENTORY_ACCOUNT", D("99.99")), Entry("C", "UNINVOICED_SHIP_RCPT", D("100"))]
    with pytest.raises(NotRecorded, match="99.99.*100.00"), session.begin_nested():
        post(session, reference, "SHIPMENT_RECEIPT", entries)
    assert session.scalars(select(AcctgTrans)).all() == []
