from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from legacy_parity.core.models import (
    INVOICE_AMOUNT,
    Invoice,
    InvoiceItem,
    OrderItem,
    OrderItemBilling,
    Shipment,
    ShipmentReceipt,
)
from legacy_parity.core.money import scaled
from legacy_parity.core.reference import Reference
from legacy_parity.core.rules import rule

ITEM_TYPE = "PINV_FPROD_ITEM"  # a finished good on a purchase invoice


@rule(
    "R3",
    when="a purchase shipment becomes received",
    does="Creates one invoice in process for the shipment's unbilled receipts. A receipt bills what the order item still "
    "allows, at the price the order item has at that moment.",
    source="product/servicedef/secas_shipment.xml 54-60; "
    "accounting/src/main/java/org/apache/ofbiz/accounting/invoice/InvoiceServices.java 1491-1632, 376-520",
)
def create_invoice(session: Session, reference: Reference, shipment: Shipment) -> None:
    receipts = session.scalars(
        select(ShipmentReceipt).where(ShipmentReceipt.shipment_id == shipment.id).order_by(ShipmentReceipt.id)
    ).all()
    billings = _billings(session, shipment.order_id)
    billed_receipts = {b.receipt_id for b in billings}
    available: dict[str, Decimal] = {}
    lines: list[tuple[ShipmentReceipt, OrderItem, Decimal]] = []
    for receipt in receipts:
        if receipt.id in billed_receipts:
            continue
        item = session.get_one(OrderItem, (receipt.order_id, receipt.order_item_seq))
        left = available.get(item.seq)
        if left is None:
            billed = [b.quantity for b in billings if b.order_item_seq == item.seq]
            left = scaled(item.quantity - sum(billed), reference.invoice_qty_scale) if billed else item.quantity
        if left > 0:
            lines.append((receipt, item, min(receipt.accepted, left)))
            rest = scaled(left - receipt.accepted, reference.invoice_qty_scale)
            left = Decimal(0) if receipt.accepted > left else rest
        available[item.seq] = left
    if not lines:
        return

    invoice = Invoice(order_id=shipment.order_id, shipment_id=shipment.id, status_id="INVOICE_IN_PROCESS")
    session.add(invoice)
    session.flush()
    for n, (receipt, item, quantity) in enumerate(lines, 1):
        seq = f"{n:05d}"
        amount = scaled(scaled(item.unit_price, reference.invoice_scale), INVOICE_AMOUNT)
        session.add(
            InvoiceItem(
                invoice_id=invoice.id, seq=seq, type_id=ITEM_TYPE, product_id=item.product_id, quantity=quantity, amount=amount
            )
        )
        session.flush()
        session.add(
            OrderItemBilling(
                invoice_id=invoice.id,
                invoice_item_seq=seq,
                order_id=item.order_id,
                order_item_seq=item.seq,
                receipt_id=receipt.id,
                quantity=quantity,
            )
        )
    session.flush()


def _billings(session: Session, order_id: int) -> list[OrderItemBilling]:
    return list(
        session.scalars(
            select(OrderItemBilling)
            .join(Invoice, Invoice.id == OrderItemBilling.invoice_id)
            .where(OrderItemBilling.order_id == order_id, Invoice.status_id != "INVOICE_CANCELLED")
        )
    )
