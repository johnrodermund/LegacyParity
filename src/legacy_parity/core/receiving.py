from collections import defaultdict
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from legacy_parity.core import invoicing, rules
from legacy_parity.core.errors import NotRecorded, Refused
from legacy_parity.core.ledger import Entry, post
from legacy_parity.core.models import (
    QUANTITY,
    UNIT_COST,
    UNIT_PRICE,
    InventoryItem,
    OrderHeader,
    OrderItem,
    OrderShipment,
    Shipment,
    ShipmentItem,
    ShipmentReceipt,
)
from legacy_parity.core.money import dec, fits, scaled
from legacy_parity.core.orders import order_items
from legacy_parity.core.reference import Reference
from legacy_parity.core.rules import rule

RECEIPTS = "product/src/main/groovy/org/apache/ofbiz/product/shipment/ShipmentReceiptServices.groovy"

# What a receipt sets off, in OFBiz's order.
ON_RECEIPT = ("R1", "R2", "R4")
ON_RECEIVE_COMMIT = ("R5",)


@rule(
    "V1",
    when="receive",
    does="Refused when nothing is accepted. The order's and the item's status aren't checked.",
    source=f"{RECEIPTS} 76-80",
)
def check_quantity(accepted: Decimal) -> None:
    if accepted <= 0:
        raise Refused("NOTHING_TO_RECEIVE", f"accepted quantity {accepted}")


@rule(
    "V2",
    when="receive",
    does="Creates a new inventory item at the receipt's cost, then the receipt, then runs the receipt's rules, and R5 last.",
    source=f"{RECEIPTS} 121-185",
)
def create_receipt(
    session: Session, reference: Reference, item: OrderItem, quantity: Decimal, unit_cost: Decimal, shipment: Shipment | None
) -> ShipmentReceipt:
    inventory = InventoryItem(product_id=item.product_id, quantity_on_hand=quantity, unit_cost=unit_cost)
    session.add(inventory)
    session.flush()
    receipt = ShipmentReceipt(
        order_id=item.order_id,
        order_item_seq=item.seq,
        shipment_id=shipment.id if shipment else None,
        inventory_item_id=inventory.id,
        product_id=item.product_id,
        accepted=quantity,
        rejected=Decimal(0),
    )
    session.add(receipt)
    session.flush()
    for rule_id in (*ON_RECEIPT, *ON_RECEIVE_COMMIT):
        rules.ALL[rule_id].run(session, reference, receipt)
        session.flush()
    return receipt


def receive(
    session: Session,
    reference: Reference,
    order: OrderHeader,
    seq: str,
    quantity: Decimal,
    unit_cost: Decimal,
    shipment_id: int | None,
) -> ShipmentReceipt:
    quantity, unit_cost = dec(quantity), dec(unit_cost)
    check_quantity(quantity)
    item = session.get(OrderItem, (order.id, seq))
    if item is None:
        raise NotRecorded(f"receiving against line {seq}, which order {order.id} doesn't have")
    shipment = session.get(Shipment, shipment_id) if shipment_id is not None else None
    if shipment_id is not None and (shipment is None or shipment.order_id != order.id):
        raise NotRecorded(f"receiving against shipment {shipment_id}, which isn't order {order.id}'s")
    if quantity != scaled(quantity, QUANTITY) or unit_cost != scaled(unit_cost, UNIT_COST):
        raise NotRecorded(f"receiving {quantity} at {unit_cost}, with more decimals than OFBiz stores")
    if not fits(quantity, QUANTITY) or not fits(unit_cost, UNIT_COST):
        raise NotRecorded(f"receiving {quantity} at {unit_cost}, more than OFBiz can store")
    if scaled(unit_cost, UNIT_PRICE) <= 0:
        raise NotRecorded(f"receiving at a cost of {unit_cost}")
    return create_receipt(session, reference, item, quantity, unit_cost, shipment)


@rule(
    "R1",
    when="a receipt is created for an order",
    does="Completes each item whose received total reaches its quantity, and the order once every item is completed. "
    "Stored directly: the status table isn't consulted, so an unapproved order can complete.",
    source="product/servicedef/secas_shipment.xml 156-159; order/minilang/order/OrderSimpleMethods.xml 52-120",
)
def complete_order(session: Session, reference: Reference, receipt: ShipmentReceipt) -> None:
    received = _received(session, receipt.order_id)
    items = order_items(session, receipt.order_id)
    for item in items:
        if item.seq in received and item.quantity <= received[item.seq]:
            item.status_id = "ITEM_COMPLETED"
    if all(item.status_id == "ITEM_COMPLETED" for item in items):
        session.get_one(OrderHeader, receipt.order_id).status_id = "ORDER_COMPLETED"


@rule(
    "R2",
    when="a receipt is created with a shipment",
    does="If shipped and received totals per product are equal, the shipment becomes received. Checked only here, "
    "before R5 raises the shipped quantity, so an over-receipt leaves it shipped.",
    source="product/servicedef/secas_shipment.xml 164-167; "
    "product/src/main/java/org/apache/ofbiz/shipment/shipment/ShipmentServices.java 724-787",
)
def receive_shipment(session: Session, reference: Reference, receipt: ShipmentReceipt) -> None:
    if receipt.shipment_id is None:
        return
    shipment = session.get_one(Shipment, receipt.shipment_id)
    if shipment.status_id != "PURCH_SHIP_SHIPPED":
        return
    shipped: dict[str, Decimal] = defaultdict(Decimal)
    for item in _shipment_items(session, shipment.id):
        shipped[item.product_id] += item.quantity
    received: dict[str, Decimal] = defaultdict(Decimal)
    for r in session.scalars(select(ShipmentReceipt).where(ShipmentReceipt.shipment_id == shipment.id)):
        received[r.product_id] += r.accepted + r.rejected
    if shipped == received:
        shipment.status_id = "PURCH_SHIP_RECEIVED"
        session.flush()
        invoicing.create_invoice(session, reference, shipment)


@rule(
    "R4",
    when="a receipt with an accepted quantity is created",
    does="Posts the accepted quantity at the inventory item's cost: credit uninvoiced receipts, debit inventory.",
    source="accounting/servicedef/secas_ledger.xml 46-50; accounting/minilang/ledger/GeneralLedgerServices.xml 1222-1323",
)
def post_receipt(session: Session, reference: Reference, receipt: ShipmentReceipt) -> None:
    if receipt.accepted <= 0:
        return
    amount = receipt.accepted * session.get_one(InventoryItem, receipt.inventory_item_id).unit_cost
    entries = [
        Entry("C", "UNINVOICED_SHIP_RCPT", amount, receipt.product_id),
        Entry("D", "INVENTORY_ACCOUNT", amount, receipt.product_id),
    ]
    post(session, reference, "SHIPMENT_RECEIPT", entries, receipt_id=receipt.id)


@rule(
    "R5",
    when="the whole receive commits",
    does="The order item takes the receipt's cost as its price, and the received total as its quantity if that is "
    "higher. With a shipment, the first shipment item of the product is raised by what wasn't issued yet.",
    source=f"product/servicedef/secas.xml 129-133; {RECEIPTS} 308-371; "
    "product/src/main/groovy/org/apache/ofbiz/product/shipment/IssuanceServices.groovy 26-44",
)
def update_order_from_receipt(session: Session, reference: Reference, receipt: ShipmentReceipt) -> None:
    item = session.get_one(OrderItem, (receipt.order_id, receipt.order_item_seq))
    item.unit_price = scaled(session.get_one(InventoryItem, receipt.inventory_item_id).unit_cost, UNIT_PRICE)
    received = _received(session, receipt.order_id)[item.seq]
    if item.quantity < received:
        item.quantity = received
    if receipt.shipment_id is None:
        return
    issued = session.scalars(
        select(OrderShipment.quantity).where(OrderShipment.order_id == item.order_id, OrderShipment.order_item_seq == item.seq)
    )
    missing = received - sum(issued, Decimal(0))
    if missing <= 0:
        return
    first = next((i for i in _shipment_items(session, receipt.shipment_id) if i.product_id == item.product_id), None)
    if first is None:
        return
    first.quantity += missing
    order_shipment = session.get(OrderShipment, (item.order_id, item.seq, first.shipment_id, first.seq))
    if order_shipment is not None:
        order_shipment.quantity += missing


def _received(session: Session, order_id: int) -> dict[str, Decimal]:
    """Accepted and rejected so far, by order item. Only items with a receipt."""
    totals: dict[str, Decimal] = defaultdict(Decimal)
    for receipt in session.scalars(select(ShipmentReceipt).where(ShipmentReceipt.order_id == order_id)):
        totals[receipt.order_item_seq] += receipt.accepted + receipt.rejected
    return totals


def _shipment_items(session: Session, shipment_id: int) -> list[ShipmentItem]:
    return list(session.scalars(select(ShipmentItem).where(ShipmentItem.shipment_id == shipment_id).order_by(ShipmentItem.seq)))
