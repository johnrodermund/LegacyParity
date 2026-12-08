from decimal import Decimal

from sqlalchemy import select

from legacy_parity.core.models import Invoice, InventoryItem, OrderHeader, OrderItem, ShipmentReceipt
from legacy_parity.core.service import OrderLine

D = Decimal


def line(seq="00001", product="GZ-1000", quantity="10", price="20"):
    return OrderLine(seq, product, D(quantity), D(price))


def rows(guard, model, **where):
    guard.session.expire_all()
    return list(guard.session.scalars(select(model).filter_by(**where).order_by(*model.__table__.primary_key.columns)))


def shipped(guard, *lines):
    """An approved order with a shipment."""
    o = guard.create_order(lines or [line()])
    guard.approve_order(o)
    guard.create_shipment(o)
    return o


def received(guard, o, seq="00001"):
    return sum((r.accepted for r in rows(guard, ShipmentReceipt, order_id=o, order_item_seq=seq)), D(0))


def item(guard, o, seq="00001"):
    [found] = rows(guard, OrderItem, order_id=o, seq=seq)
    return found


def status(guard, o):
    [found] = rows(guard, OrderHeader, id=o)
    return found.status_id


def invoices(guard, o):
    return rows(guard, Invoice, order_id=o)


def unit_costs(guard):
    return [i.unit_cost for i in rows(guard, InventoryItem)]
