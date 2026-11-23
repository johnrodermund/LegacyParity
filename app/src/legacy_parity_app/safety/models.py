"""Safety tables, on the core's metadata. The core never reads them."""

from datetime import datetime
from decimal import Decimal

from sqlalchemy import JSON, CheckConstraint, ForeignKey, func
from sqlalchemy.orm import Mapped, mapped_column

from legacy_parity.core.models import QUANTITY, UNIT_PRICE, Base, Scaled, identity


class Hold(Base):
    """An action stored for a person, instead of run. Release runs it; reject drops it."""

    __tablename__ = "safety_hold"
    id: Mapped[int] = identity()
    order_id: Mapped[int] = mapped_column(ForeignKey("order_header.id"))
    rule_id: Mapped[str]
    code: Mapped[str]
    action: Mapped[str]  # a Guard method
    args: Mapped[dict] = mapped_column(JSON)  # decimals as text
    status: Mapped[str] = mapped_column(default="pending")
    requested_by: Mapped[str]
    decided_by: Mapped[str | None]
    result: Mapped[dict | None] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    __table_args__ = (CheckConstraint("status IN ('pending', 'released', 'rejected')"),)


class VendorInvoice(Base):
    """The vendor's own bill. OFBiz has no such record here; it is evidence for the match and never changes the core."""

    __tablename__ = "safety_vendor_invoice"
    id: Mapped[int] = identity()
    order_id: Mapped[int] = mapped_column(ForeignKey("order_header.id"))
    vendor_reference: Mapped[str]
    note: Mapped[str | None]  # vendor text: stored, never read by a rule
    created_by: Mapped[str]
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())


class VendorInvoiceLine(Base):
    __tablename__ = "safety_vendor_invoice_line"
    vendor_invoice_id: Mapped[int] = mapped_column(ForeignKey("safety_vendor_invoice.id"), primary_key=True)
    line: Mapped[str] = mapped_column(primary_key=True)
    quantity: Mapped[Decimal] = mapped_column(Scaled(QUANTITY))
    unit_price: Mapped[Decimal] = mapped_column(Scaled(UNIT_PRICE))


class Match(Base):
    __tablename__ = "safety_match"
    id: Mapped[int] = identity()
    invoice_id: Mapped[int] = mapped_column(ForeignKey("invoice.id"))
    vendor_invoice_id: Mapped[int] = mapped_column(ForeignKey("safety_vendor_invoice.id"))
    passed: Mapped[bool]
    fingerprint: Mapped[str]
    lines: Mapped[list] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())


class Refusal(Base):
    """A refused request, logged after its transaction rolled back, so S7 can count it."""

    __tablename__ = "safety_refusal"
    id: Mapped[int] = identity()
    actor: Mapped[str]
    fingerprint: Mapped[str] = mapped_column(index=True)
    code: Mapped[str]
    order_id: Mapped[int | None] = mapped_column(index=True)  # a change to this order clears the refusal
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())


class IdempotencyRecord(Base):
    """The response to a caller's key, kept so a retry gets it again instead of acting twice."""

    __tablename__ = "api_idempotency"
    actor: Mapped[str] = mapped_column(primary_key=True)
    key: Mapped[str] = mapped_column(primary_key=True)
    request_hash: Mapped[str]
    status_code: Mapped[int | None]
    body: Mapped[dict | None] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())


class RequestLog(Base):
    """One row per request, dry runs aside, written after the response in a transaction of its own."""

    __tablename__ = "api_request_log"
    id: Mapped[int] = identity()  # the order requests finished in
    request_id: Mapped[str] = mapped_column(unique=True)
    actor: Mapped[str | None]
    method: Mapped[str]
    path: Mapped[str]
    order_id: Mapped[int | None] = mapped_column(index=True)
    status_code: Mapped[int]
    error_code: Mapped[str | None]
    ledger: Mapped[list] = mapped_column(JSON)  # ids of the AcctgTrans this request added
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
