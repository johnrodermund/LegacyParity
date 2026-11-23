"""What this caller can usefully do next on an order, from its state, the status table and the safety rules."""

from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from legacy_parity.core.models import Invoice, OrderHeader, OrderItem, Shipment, ShipmentReceipt
from legacy_parity.core.reference import Reference

from legacy_parity_app.api.auth import Caller
from legacy_parity_app.safety.matching import current_match
from legacy_parity_app.safety.models import VendorInvoice
from legacy_parity_app.safety.holds import pending_holds
from legacy_parity_app.safety.settings import Settings

IN_PROCESS = "INVOICE_IN_PROCESS"


def allowed_actions(session: Session, reference: Reference, settings: Settings, caller: Caller, order_id: int) -> list[str]:
    order = session.get(OrderHeader, order_id)
    if order is None:
        return []
    requester, receiver, approver = (s in caller.scopes for s in ("requester", "receiver", "approver"))
    items = list(session.scalars(select(OrderItem).filter_by(order_id=order_id)))
    approved = [i for i in items if i.status_id == "ITEM_APPROVED"]
    has_shipment = session.scalars(select(Shipment.id).filter_by(order_id=order_id)).first() is not None
    in_process = list(session.scalars(select(Invoice).filter_by(order_id=order_id, status_id=IN_PROCESS)))
    has_vendor_invoice = session.scalars(select(VendorInvoice.id).filter_by(order_id=order_id)).first() is not None
    has_holds = bool(pending_holds(session, order_id))

    def receivable(item: OrderItem) -> bool:
        if not settings.safety:
            return True
        received = session.scalar(
            select(func.coalesce(func.sum(ShipmentReceipt.accepted), 0)).where(
                ShipmentReceipt.order_id == order_id, ShipmentReceipt.order_item_seq == item.seq
            )
        )
        return Decimal(received) < item.quantity

    offered = {
        # Other moves the table allows, such as completed to approved, are ones the core won't guess at.
        "approve_order": requester
        and order.status_id == "ORDER_CREATED"
        and reference.allows(order.status_id, "ORDER_APPROVED"),
        "create_shipment": receiver and bool(approved) and not has_shipment,
        "receive": receiver and any(receivable(i) for i in approved),
        "record_vendor_invoice": requester and order.status_id in ("ORDER_APPROVED", "ORDER_COMPLETED"),
        "match_invoice": requester and bool(in_process) and has_vendor_invoice,
        "edit_invoice_item": requester and bool(in_process),
        "mark_invoice_ready": requester
        and any(not settings.safety or current_match(session, i.id) is not None for i in in_process),
        "release_hold": approver and has_holds,
        "reject_hold": approver and has_holds,
    }
    return [name for name, ok in offered.items() if ok]
