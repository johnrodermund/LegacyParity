"""What the API shows of the core's rows. Every number is a string."""

from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from legacy_parity.core.models import (
    Invoice,
    InvoiceItem,
    OrderHeader,
    OrderItem,
    OrderItemBilling,
    Shipment,
    ShipmentReceipt,
)

from legacy_parity_app.safety.errors import Problem, num
from legacy_parity_app.safety.matching import current_match
from legacy_parity_app.safety.models import Hold, Match


def order_view(session: Session, order_id: int) -> dict:
    order = session.get(OrderHeader, order_id)
    if order is None:
        raise Problem("NOT_FOUND", f"order {order_id}")
    received = dict(
        session.execute(
            select(ShipmentReceipt.order_item_seq, func.sum(ShipmentReceipt.accepted))
            .where(ShipmentReceipt.order_id == order_id)
            .group_by(ShipmentReceipt.order_item_seq)
        ).all()
    )
    items = session.scalars(select(OrderItem).filter_by(order_id=order_id).order_by(OrderItem.seq))
    shipment = session.scalars(select(Shipment).filter_by(order_id=order_id).order_by(Shipment.id)).first()
    invoices = session.scalars(select(Invoice).filter_by(order_id=order_id).order_by(Invoice.id))
    return {
        "id": order.id,
        "status": order.status_id,
        "grand_total": str(order.grand_total),
        "items": [
            {
                "line": i.seq,
                "product": i.product_id,
                "quantity": num(i.quantity),
                "unit_price": num(i.unit_price),
                "status": i.status_id,
                "received": num(Decimal(received.get(i.seq, 0))),
            }
            for i in items
        ],
        "shipment": None if shipment is None else {"id": shipment.id, "status": shipment.status_id},
        "invoices": [{"id": i.id, "status": i.status_id} for i in invoices],
    }


def invoice_view(session: Session, invoice_id: int) -> dict:
    invoice = session.get(Invoice, invoice_id)
    if invoice is None:
        raise Problem("NOT_FOUND", f"invoice {invoice_id}")
    lines = dict(
        session.execute(
            select(OrderItemBilling.invoice_item_seq, OrderItemBilling.order_item_seq).filter_by(invoice_id=invoice_id)
        ).all()
    )
    items = session.scalars(select(InvoiceItem).filter_by(invoice_id=invoice_id).order_by(InvoiceItem.seq))
    latest = session.scalars(select(Match).filter_by(invoice_id=invoice_id).order_by(Match.id.desc())).first()
    current = current_match(session, invoice_id)
    return {
        "id": invoice.id,
        "order_id": invoice.order_id,
        "status": invoice.status_id,
        "items": [
            {"seq": i.seq, "line": lines.get(i.seq), "product": i.product_id, "quantity": num(i.quantity), "amount": num(i.amount)}
            for i in items
        ],
        "match": None
        if latest is None
        else {"passed": latest.passed, "current": current is not None and current.id == latest.id, "lines": latest.lines},
    }


def hold_view(hold: Hold) -> dict:
    return {
        "id": hold.id,
        "order_id": hold.order_id,
        "rule": hold.rule_id,
        "code": hold.code,
        "action": hold.action,
        "args": hold.args,
        "status": hold.status,
        "requested_by": hold.requested_by,
        "decided_by": hold.decided_by,
    }
