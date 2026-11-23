from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from legacy_parity.core.errors import NotRecorded, Refused
from legacy_parity.core.ledger import Entry, post
from legacy_parity.core.models import (
    INVOICE_AMOUNT,
    Invoice,
    InvoiceItem,
    OrderItem,
    OrderItemBilling,
    Shipment,
    ShipmentReceipt,
)
from legacy_parity.core.money import dec, fits, scaled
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


@rule(
    "E1",
    when="edit_invoice_item",
    does="Refused unless the invoice is in process. Sets the amount and posts nothing.",
    source="accounting/servicedef/services_invoice.xml 131-138; "
    "accounting/src/main/groovy/org/apache/ofbiz/accounting/invoice/InvoiceServicesScript.groovy 293-303, 376-395",
)
def edit_item(session: Session, invoice: Invoice, seq: str, amount: Decimal) -> None:
    amount = scaled(dec(amount), INVOICE_AMOUNT)
    if not fits(amount, INVOICE_AMOUNT):
        raise NotRecorded(f"an invoice amount of {amount}, more than OFBiz can store")
    if invoice.status_id != "INVOICE_IN_PROCESS":
        raise Refused("INVOICE_NOT_IN_PROCESS", f"invoice {invoice.id} is {invoice.status_id}")
    item = session.get(InvoiceItem, (invoice.id, seq))
    if item is None:
        raise Refused("NOT_FOUND", f"invoice {invoice.id} item {seq}")
    item.amount = amount


@rule(
    "I1",
    when="set_invoice_status",
    does="The same status again has no effect; a change the table lacks is refused. Becoming ready from anything but "
    "ready or paid runs R6.",
    source="accounting/src/main/groovy/org/apache/ofbiz/accounting/invoice/InvoiceServicesScript.groovy 234-260; "
    "accounting/servicedef/secas_ledger.xml 91-99",
)
def set_status(session: Session, reference: Reference, invoice: Invoice, status_id: str) -> None:
    old = invoice.status_id
    if old == status_id:
        return
    if not reference.allows(old, status_id):
        raise Refused("INVALID_STATUS_CHANGE", f"{old} to {status_id}")
    if status_id != "INVOICE_READY":
        raise NotRecorded(f"an invoice changing from {old} to {status_id}")
    invoice.status_id = status_id
    session.flush()
    if old != "INVOICE_PAID":
        post_invoice(session, reference, invoice)


@rule(
    "R6",
    when="an invoice becomes ready",
    does="Per item: a price variance debit if the invoice differs from the order item's price now, then a debit of the "
    "order's amount. Last, a credit of the invoice total to accounts payable.",
    source="accounting/minilang/ledger/GeneralLedgerServices.xml 1970-2156",
)
def post_invoice(session: Session, reference: Reference, invoice: Invoice) -> None:
    scale = reference.ledger_scale
    entries, total = [], Decimal(0)
    items = session.scalars(select(InvoiceItem).where(InvoiceItem.invoice_id == invoice.id).order_by(InvoiceItem.seq)).all()
    for item in items:
        from_invoice = scaled(item.quantity * item.amount, scale)
        total += from_invoice
        billing = session.get_one(OrderItemBilling, (invoice.id, item.seq))
        order_item = session.get_one(OrderItem, (billing.order_id, billing.order_item_seq))
        from_order = scaled(billing.quantity * order_item.unit_price, scale)
        if from_invoice != from_order and from_order > 0:
            entries.append(Entry("D", "PURCHASE_PRICE_VAR", from_invoice - from_order, item.product_id))
        entries.append(Entry("D", item.type_id, from_order if from_order > 0 else from_invoice, item.product_id))
    entries.append(Entry("C", "ACCOUNTS_PAYABLE", total))
    post(session, reference, "PURCHASE_INVOICE", entries, invoice_id=invoice.id)


def _billings(session: Session, order_id: int) -> list[OrderItemBilling]:
    return list(
        session.scalars(
            select(OrderItemBilling)
            .join(Invoice, Invoice.id == OrderItemBilling.invoice_id)
            .where(OrderItemBilling.order_id == order_id, Invoice.status_id != "INVOICE_CANCELLED")
        )
    )
