"""What the API shows of the core's rows. Every number is a string."""

from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from legacy_parity.core.models import Invoice, OrderHeader, OrderItem, Shipment, ShipmentReceipt

from legacy_parity_app.safety.errors import Problem, num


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
