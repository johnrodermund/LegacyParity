"""Three-way match: the vendor's invoice against the order, the accepted receipts and the generated invoice."""

import hashlib
import json
from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from legacy_parity.core.models import QUANTITY, UNIT_PRICE, InvoiceItem, OrderItem, OrderItemBilling, ShipmentReceipt
from legacy_parity.core.money import fits

from legacy_parity_app.safety.errors import Problem, num
from legacy_parity_app.safety.models import Match, VendorInvoice, VendorInvoiceLine


@dataclass(frozen=True)
class VendorLine:
    line: str
    quantity: Decimal
    unit_price: Decimal


@dataclass(frozen=True)
class MatchResult:
    passed: bool
    lines: list[dict]
    match_id: int


def check_vendor_lines(lines: Sequence[VendorLine]) -> None:
    def bad(message: str) -> Problem:
        return Problem("INVALID_VENDOR_INVOICE", message, next_steps=["correct the vendor invoice and send it again"])

    if not lines:
        raise bad("a vendor invoice needs at least one line")
    if len({v.line for v in lines}) < len(lines):
        raise bad("each order line may appear once")
    for v in lines:
        if v.quantity <= 0 or v.unit_price < 0:
            raise bad(f"line {v.line}: quantity must be above zero and price zero or more")
        for value, scale in ((v.quantity, QUANTITY), (v.unit_price, UNIT_PRICE)):
            if not fits(value, scale) or value != value.quantize(Decimal(1).scaleb(-scale)):
                raise bad(f"line {v.line}: {value} has more than {scale} decimals or is too large")


def latest_vendor_invoice(session: Session, order_id: int) -> VendorInvoice | None:
    query = select(VendorInvoice).where(VendorInvoice.order_id == order_id).order_by(VendorInvoice.id.desc())
    return session.scalars(query).first()


def compare(session: Session, invoice_id: int, order_id: int, vendor: VendorInvoice) -> list[dict]:
    """One line per order line, then one per vendor line that names no order line."""
    billed = {
        v.line: v for v in session.scalars(select(VendorInvoiceLine).filter_by(vendor_invoice_id=vendor.id))
    }
    items = list(session.scalars(select(OrderItem).filter_by(order_id=order_id).order_by(OrderItem.seq)))
    lines = []
    for item in items:
        received = Decimal(
            session.scalar(
                select(func.coalesce(func.sum(ShipmentReceipt.accepted), 0)).where(
                    ShipmentReceipt.order_id == order_id, ShipmentReceipt.order_item_seq == item.seq
                )
            )
        )
        amounts = list(
            session.scalars(
                select(InvoiceItem.amount)
                .join(
                    OrderItemBilling,
                    (OrderItemBilling.invoice_id == InvoiceItem.invoice_id)
                    & (OrderItemBilling.invoice_item_seq == InvoiceItem.seq),
                )
                .where(InvoiceItem.invoice_id == invoice_id, OrderItemBilling.order_item_seq == item.seq)
                .order_by(InvoiceItem.seq)
            )
        )
        v = billed.pop(item.seq, None)
        problems = []
        if v is not None:
            if v.quantity > received:
                problems.append("BILLED_MORE_THAN_RECEIVED")
            if v.unit_price != item.unit_price:
                problems.append("PRICE_DIFFERS_FROM_ORDER")
            if any(amount != v.unit_price for amount in amounts):
                problems.append("INVOICE_DIFFERS_FROM_VENDOR")
        lines.append(
            {
                "line": item.seq,
                "ordered": num(item.quantity),
                "received": num(received),
                "billed": num(v.quantity) if v else "0",
                "order_price": num(item.unit_price),
                "vendor_price": num(v.unit_price) if v else None,
                "invoice_amounts": [num(a) for a in amounts],
                "problems": problems,
            }
        )
    for v in billed.values():
        lines.append(
            {
                "line": v.line,
                "ordered": "0",
                "received": "0",
                "billed": num(v.quantity),
                "order_price": None,
                "vendor_price": num(v.unit_price),
                "invoice_amounts": [],
                "problems": ["UNKNOWN_LINE"],
            }
        )
    return lines


def record_match(session: Session, invoice_id: int, order_id: int, vendor: VendorInvoice) -> MatchResult:
    lines = compare(session, invoice_id, order_id, vendor)
    has_vendor_line = any(line["vendor_price"] is not None for line in lines)
    passed = has_vendor_line and not any(line["problems"] for line in lines)
    match = Match(
        invoice_id=invoice_id,
        vendor_invoice_id=vendor.id,
        passed=passed,
        fingerprint=fingerprint(session, invoice_id, vendor.id),
        lines=lines,
    )
    session.add(match)
    session.flush()
    return MatchResult(passed, lines, match.id)


def fingerprint(session: Session, invoice_id: int, vendor_invoice_id: int) -> str:
    items = session.scalars(select(InvoiceItem).filter_by(invoice_id=invoice_id).order_by(InvoiceItem.seq))
    content = [vendor_invoice_id, [[i.seq, num(i.quantity), num(i.amount)] for i in items]]
    return hashlib.sha256(json.dumps(content).encode()).hexdigest()


def current_match(session: Session, invoice_id: int) -> Match | None:
    """The latest match, if it passed, is of the order's latest vendor invoice, and the invoice hasn't changed since."""
    latest = session.scalars(select(Match).filter_by(invoice_id=invoice_id).order_by(Match.id.desc())).first()
    if latest is None or not latest.passed:
        return None
    vendor = session.get_one(VendorInvoice, latest.vendor_invoice_id)
    newest = latest_vendor_invoice(session, vendor.order_id)
    if newest is None or newest.id != vendor.id:
        return None
    return latest if latest.fingerprint == fingerprint(session, invoice_id, vendor.id) else None
