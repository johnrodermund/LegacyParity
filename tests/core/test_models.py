from decimal import Decimal

import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError, StatementError

from legacy_parity.core.models import AcctgTrans, AcctgTransEntry, InventoryItem, OrderHeader, OrderItem, ShipmentReceipt

D = Decimal


def order(session):
    header = OrderHeader(status_id="ORDER_CREATED", grand_total=D("100.00"))
    session.add(header)
    session.flush()
    return header


def item(header, **fields):
    defaults = {"quantity": D("12"), "unit_price": D("33.333"), "status_id": "ITEM_CREATED"}
    return OrderItem(order_id=header.id, seq="00001", product_id="GZ-1000", **defaults | fields)


def test_unrounded_value_refused_before_the_database(session):
    session.add(item(order(session), unit_price=D("33.3334")))
    with pytest.raises(StatementError, match="33.3334"):
        session.flush()


def test_float_refused(session):
    session.add(item(order(session), unit_price=33.5))
    with pytest.raises(StatementError, match="33.5"):
        session.flush()


def test_round_trip_keeps_value_and_scale(session):
    session.add(item(order(session)))
    session.flush()
    session.expire_all()
    got = session.scalars(select(OrderItem)).one()
    assert (str(got.unit_price), str(got.quantity)) == ("33.333", "12.000000")


def test_entry_needs_a_valid_flag_and_a_positive_amount(session):
    for bad in ({"flag": "X"}, {"amount": D("-1.00")}):
        with pytest.raises(IntegrityError), session.begin_nested():
            trans = AcctgTrans(type_id="SHIPMENT_RECEIPT", is_posted=True)
            session.add(trans)
            session.flush()
            fields = {"flag": "D", "amount": D("1.00"), "gl_account_id": "140000", "seq": "00001"} | bad
            session.add(AcctgTransEntry(trans_id=trans.id, **fields))
            session.flush()


def test_receipt_needs_an_existing_order(session):
    inventory = InventoryItem(product_id="GZ-1000", quantity_on_hand=D("1"), unit_cost=D("20"))
    session.add(inventory)
    session.flush()
    session.add(
        ShipmentReceipt(
            order_id=999999, order_item_seq="00001", inventory_item_id=inventory.id, product_id="GZ-1000",
            accepted=D("1"), rejected=D("0"),
        )
    )  # fmt: skip
    with pytest.raises(IntegrityError):
        session.flush()
