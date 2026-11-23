"""Tables, in OFBiz's vocabulary. Values are rounded before they get here: an unrounded one is an error."""

import os
from decimal import Decimal

from sqlalchemy import CheckConstraint, ForeignKey, ForeignKeyConstraint, Identity, Numeric
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column
from sqlalchemy.types import TypeDecorator

QUANTITY = 6
UNIT_PRICE = 3
UNIT_COST = 6
INVOICE_AMOUNT = 3
MONEY = 2


def database_url() -> str:
    return os.environ.get("DATABASE_URL", "postgresql+psycopg://parity:parity@127.0.0.1:5433/parity")


class Scaled(TypeDecorator):
    """NUMERIC(18, scale) that never lets the database round."""

    impl = Numeric
    cache_ok = True

    def __init__(self, scale: int):
        super().__init__(18, scale)
        self.scale = scale

    def process_bind_param(self, value, dialect):
        if value is None:
            return None
        if not isinstance(value, Decimal) or value != value.quantize(Decimal(1).scaleb(-self.scale)):
            raise ValueError(f"{value!r} isn't a Decimal rounded to {self.scale} places")
        return value


class Base(DeclarativeBase):
    pass


def identity():
    return mapped_column(Identity(), primary_key=True)


class OrderHeader(Base):
    __tablename__ = "order_header"
    id: Mapped[int] = identity()
    status_id: Mapped[str]
    grand_total: Mapped[Decimal] = mapped_column(Scaled(MONEY))


class OrderItem(Base):
    __tablename__ = "order_item"
    order_id: Mapped[int] = mapped_column(ForeignKey("order_header.id"), primary_key=True)
    seq: Mapped[str] = mapped_column(primary_key=True)
    product_id: Mapped[str]
    quantity: Mapped[Decimal] = mapped_column(Scaled(QUANTITY))
    unit_price: Mapped[Decimal] = mapped_column(Scaled(UNIT_PRICE))
    status_id: Mapped[str]


class Shipment(Base):
    __tablename__ = "shipment"
    id: Mapped[int] = identity()
    order_id: Mapped[int] = mapped_column(ForeignKey("order_header.id"))
    status_id: Mapped[str]


class ShipmentItem(Base):
    __tablename__ = "shipment_item"
    shipment_id: Mapped[int] = mapped_column(ForeignKey("shipment.id"), primary_key=True)
    seq: Mapped[str] = mapped_column(primary_key=True)
    product_id: Mapped[str]
    quantity: Mapped[Decimal] = mapped_column(Scaled(QUANTITY))


class OrderShipment(Base):
    __tablename__ = "order_shipment"
    order_id: Mapped[int] = mapped_column(primary_key=True)
    order_item_seq: Mapped[str] = mapped_column(primary_key=True)
    shipment_id: Mapped[int] = mapped_column(primary_key=True)
    shipment_item_seq: Mapped[str] = mapped_column(primary_key=True)
    quantity: Mapped[Decimal] = mapped_column(Scaled(QUANTITY))
    __table_args__ = (
        ForeignKeyConstraint(["order_id", "order_item_seq"], ["order_item.order_id", "order_item.seq"]),
        ForeignKeyConstraint(["shipment_id", "shipment_item_seq"], ["shipment_item.shipment_id", "shipment_item.seq"]),
    )


class InventoryItem(Base):
    __tablename__ = "inventory_item"
    id: Mapped[int] = identity()
    product_id: Mapped[str]
    quantity_on_hand: Mapped[Decimal] = mapped_column(Scaled(QUANTITY))
    unit_cost: Mapped[Decimal] = mapped_column(Scaled(UNIT_COST))


class ShipmentReceipt(Base):
    __tablename__ = "shipment_receipt"
    id: Mapped[int] = identity()
    order_id: Mapped[int]
    order_item_seq: Mapped[str]
    shipment_id: Mapped[int | None] = mapped_column(ForeignKey("shipment.id"))
    inventory_item_id: Mapped[int] = mapped_column(ForeignKey("inventory_item.id"))
    product_id: Mapped[str]
    accepted: Mapped[Decimal] = mapped_column(Scaled(QUANTITY))
    rejected: Mapped[Decimal] = mapped_column(Scaled(QUANTITY))
    __table_args__ = (
        ForeignKeyConstraint(["order_id", "order_item_seq"], ["order_item.order_id", "order_item.seq"]),
    )


class Invoice(Base):
    __tablename__ = "invoice"
    id: Mapped[int] = identity()
    order_id: Mapped[int] = mapped_column(ForeignKey("order_header.id"))
    shipment_id: Mapped[int] = mapped_column(ForeignKey("shipment.id"))
    status_id: Mapped[str]


class InvoiceItem(Base):
    __tablename__ = "invoice_item"
    invoice_id: Mapped[int] = mapped_column(ForeignKey("invoice.id"), primary_key=True)
    seq: Mapped[str] = mapped_column(primary_key=True)
    type_id: Mapped[str]
    product_id: Mapped[str]
    quantity: Mapped[Decimal] = mapped_column(Scaled(QUANTITY))
    amount: Mapped[Decimal] = mapped_column(Scaled(INVOICE_AMOUNT))


class OrderItemBilling(Base):
    __tablename__ = "order_item_billing"
    invoice_id: Mapped[int] = mapped_column(primary_key=True)
    invoice_item_seq: Mapped[str] = mapped_column(primary_key=True)
    order_id: Mapped[int]
    order_item_seq: Mapped[str]
    receipt_id: Mapped[int] = mapped_column(ForeignKey("shipment_receipt.id"))
    quantity: Mapped[Decimal] = mapped_column(Scaled(QUANTITY))
    __table_args__ = (
        ForeignKeyConstraint(["invoice_id", "invoice_item_seq"], ["invoice_item.invoice_id", "invoice_item.seq"]),
        ForeignKeyConstraint(["order_id", "order_item_seq"], ["order_item.order_id", "order_item.seq"]),
    )


class AcctgTrans(Base):
    __tablename__ = "acctg_trans"
    id: Mapped[int] = identity()
    type_id: Mapped[str]
    is_posted: Mapped[bool]
    invoice_id: Mapped[int | None] = mapped_column(ForeignKey("invoice.id"))
    receipt_id: Mapped[int | None] = mapped_column(ForeignKey("shipment_receipt.id"))


class AcctgTransEntry(Base):
    __tablename__ = "acctg_trans_entry"
    trans_id: Mapped[int] = mapped_column(ForeignKey("acctg_trans.id"), primary_key=True)
    seq: Mapped[str] = mapped_column(primary_key=True)
    flag: Mapped[str]
    gl_account_type_id: Mapped[str | None]
    gl_account_id: Mapped[str]
    amount: Mapped[Decimal] = mapped_column(Scaled(MONEY))
    __table_args__ = (CheckConstraint("flag IN ('D', 'C')"), CheckConstraint("amount >= 0"))
