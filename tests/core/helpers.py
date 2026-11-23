from decimal import Decimal

from sqlalchemy import select

from legacy_parity.core.models import AcctgTrans, AcctgTransEntry, InvoiceItem, OrderHeader, OrderItem
from legacy_parity.core.service import OrderLine

D = Decimal


def line(seq="00001", product="GZ-1000", quantity="10", price="20"):
    return OrderLine(seq, product, D(quantity), D(price))


def rows(core, model, **where):
    core.session.expire_all()
    return list(core.session.scalars(select(model).filter_by(**where).order_by(*model.__table__.primary_key.columns)))


def one(core, model, **where):
    [row] = rows(core, model, **where)
    return row


def order(core, order_id):
    return one(core, OrderHeader, id=order_id)


def items(core, order_id):
    return rows(core, OrderItem, order_id=order_id)


def shipped(core, *lines):
    """An approved order with a shipment."""
    o = core.create_order(lines or [line()])
    core.approve_order(o)
    return o, core.create_shipment(o)


def receive(core, o, s, quantity, cost="20", seq="00001"):
    return core.receive(o, seq, D(quantity), D(cost), s)


def ledger(core):
    return [
        (t.type_id, [(e.flag, e.gl_account_id, e.amount) for e in rows(core, AcctgTransEntry, trans_id=t.id)])
        for t in rows(core, AcctgTrans)
    ]


def receipt_posting(amount):
    return ("SHIPMENT_RECEIPT", [("C", "214000", D(amount)), ("D", "140000", D(amount))])


def billed(core):
    return [(i.seq, i.quantity, i.amount) for i in rows(core, InvoiceItem)]
