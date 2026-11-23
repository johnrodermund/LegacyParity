from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from legacy_parity.core.errors import NotRecorded, Refused
from legacy_parity.core.models import (
    QUANTITY,
    UNIT_PRICE,
    OrderHeader,
    OrderItem,
    OrderShipment,
    Shipment,
    ShipmentItem,
)
from legacy_parity.core.money import dec, fits, scaled
from legacy_parity.core.reference import Reference
from legacy_parity.core.rules import rule

PRODUCTS = ("GZ-1000", "GZ-2644")  # the recorded ones, both finished goods


@dataclass(frozen=True)
class OrderLine:
    seq: str
    product_id: str
    quantity: Decimal
    unit_price: Decimal


def order_items(session: Session, order_id: int) -> list[OrderItem]:
    return list(session.scalars(select(OrderItem).where(OrderItem.order_id == order_id).order_by(OrderItem.seq)))


@rule(
    "O1",
    when="create_order",
    does="Totals each line at order scale, then sums. Nothing updates the total later.",
    source="order/src/main/java/org/apache/ofbiz/order/order/OrderReadHelper.java 2950-2959, 3168-3226",
)
def grand_total(reference: Reference, items: Sequence[OrderItem]) -> Decimal:
    return sum((scaled(i.quantity * i.unit_price, reference.order_scale) for i in items), Decimal(0))


def create_order(session: Session, reference: Reference, lines: Sequence[OrderLine]) -> OrderHeader:
    if not lines:
        raise NotRecorded("an order without lines")
    if len({line.seq for line in lines}) < len(lines):
        raise NotRecorded("two lines with the same sequence")
    items = []
    for line in lines:
        quantity, price = scaled(dec(line.quantity), QUANTITY), scaled(dec(line.unit_price), UNIT_PRICE)
        if line.product_id not in PRODUCTS:
            raise NotRecorded(f"product {line.product_id}")
        if quantity <= 0 or price <= 0 or not fits(quantity, QUANTITY) or not fits(price, UNIT_PRICE):
            raise NotRecorded(f"an order line of {quantity} at {price}")
        items.append(
            OrderItem(seq=line.seq, product_id=line.product_id, quantity=quantity, unit_price=price, status_id="ITEM_CREATED")
        )
    order = OrderHeader(status_id="ORDER_CREATED", grand_total=grand_total(reference, items))
    session.add(order)
    session.flush()
    for item in items:
        item.order_id = order.id
    session.add_all(items)
    session.flush()
    return order


@rule(
    "O2",
    when="approve_order",
    does="Approves the order, and each item that isn't completed or cancelled when the status table allows it. The same "
    "status again has no effect; an order change the table lacks is refused.",
    source="order/src/main/java/org/apache/ofbiz/order/order/OrderServices.java 2543-2600, 2395-2499",
)
def approve(session: Session, reference: Reference, order: OrderHeader) -> None:
    if order.status_id == "ORDER_APPROVED":
        return
    if not reference.allows(order.status_id, "ORDER_APPROVED"):
        raise Refused("INVALID_STATUS_CHANGE", f"{order.status_id} to ORDER_APPROVED")
    if order.status_id != "ORDER_CREATED":
        raise NotRecorded(f"approving from {order.status_id}")
    order.status_id = "ORDER_APPROVED"
    for item in order_items(session, order.id):
        if item.status_id not in ("ITEM_COMPLETED", "ITEM_CANCELLED") and reference.allows(item.status_id, "ITEM_APPROVED"):
            item.status_id = "ITEM_APPROVED"


@rule(
    "S1",
    when="create_shipment",
    does="Ships every approved item in full, in one shipment that starts as shipped; items of one product share a "
    "shipment item. No approved item: refused.",
    source="product/src/main/groovy/org/apache/ofbiz/product/shipment/ShipmentServices.groovy 875-919, 996-1035; "
    "product/minilang/shipment/issuance/IssuanceServices.xml 65-89, 363-432",
)
def ship(session: Session, order: OrderHeader) -> Shipment:
    items = [i for i in order_items(session, order.id) if i.status_id == "ITEM_APPROVED"]
    if not items:
        raise Refused("NOTHING_TO_SHIP", f"order {order.id} has no approved item")
    if session.scalars(select(Shipment.id).where(Shipment.order_id == order.id)).first() is not None:
        raise NotRecorded("a second shipment for an order")
    shipment = Shipment(order_id=order.id, status_id="PURCH_SHIP_SHIPPED")
    session.add(shipment)
    session.flush()
    shared: dict[str, ShipmentItem] = {}
    for item in items:
        shipment_item = shared.get(item.product_id)
        if shipment_item is None:
            seq = f"{len(shared) + 1:05d}"
            shipment_item = ShipmentItem(shipment_id=shipment.id, seq=seq, product_id=item.product_id, quantity=item.quantity)
            shared[item.product_id] = shipment_item
            session.add(shipment_item)
            session.flush()
        else:
            shipment_item.quantity += item.quantity
        # One order shipment per order item and shipment item: a repeated one would be added to, but can't occur here.
        session.add(
            OrderShipment(
                order_id=order.id,
                order_item_seq=item.seq,
                shipment_id=shipment.id,
                shipment_item_seq=shipment_item.seq,
                quantity=item.quantity,
            )
        )
    session.flush()
    return shipment
