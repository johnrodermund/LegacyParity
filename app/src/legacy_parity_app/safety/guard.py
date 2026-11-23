"""The core's actions behind the safety rules. Rules run under the order's row lock, before the core."""

from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from legacy_parity.core.errors import NotRecorded, Refused
from legacy_parity.core.models import Invoice, OrderHeader, OrderItem, Shipment, ShipmentReceipt
from legacy_parity.core.reference import Reference
from legacy_parity.core.service import Core, OrderLine

from legacy_parity_app.safety.errors import Blocked, Problem, from_core, num
from legacy_parity_app.safety.rules import BY_ID
from legacy_parity_app.safety.settings import Settings

NONE: frozenset[str] = frozenset()


class Guard:
    def __init__(self, session: Session, reference: Reference, settings: Settings, actor: str):
        self.session = session
        self.reference = reference
        self.settings = settings
        self.actor = actor
        self.core = Core(session, reference)

    def rule_on(self, rule_id: str, skip: frozenset[str] = NONE) -> bool:
        return self.settings.safety and rule_id not in skip

    # Actions

    def create_order(self, lines: Sequence[OrderLine], skip: frozenset[str] = NONE) -> int:
        return self._core(lambda: self.core.create_order(lines))

    def approve_order(self, order_id: int, skip: frozenset[str] = NONE) -> None:
        with self.locked(order_id):
            self._core(lambda: self.core.approve_order(order_id))

    def create_shipment(self, order_id: int, skip: frozenset[str] = NONE) -> int:
        with self.locked(order_id):
            return self._core(lambda: self.core.create_shipment(order_id))

    def receive(
        self,
        order_id: int,
        line: str,
        quantity: Decimal,
        unit_cost: Decimal | None = None,
        skip: frozenset[str] = NONE,
    ) -> int:
        with self.locked(order_id):
            item = self.order_item(order_id, line)
            if self.rule_on("S1", skip):
                self._check_over_receipt(item, quantity)
            cost = item.unit_price if unit_cost is None else unit_cost
            shipment = self.session.scalars(select(Shipment.id).where(Shipment.order_id == order_id)).first()
            return self._core(lambda: self.core.receive(order_id, line, quantity, cost, shipment))

    def edit_invoice_item(self, invoice_id: int, seq: str, amount: Decimal, skip: frozenset[str] = NONE) -> None:
        with self.locked(self.invoice_order(invoice_id)):
            self._core(lambda: self.core.edit_invoice_item(invoice_id, seq, amount))

    def set_invoice_status(self, invoice_id: int, status: str, skip: frozenset[str] = NONE) -> None:
        with self.locked(self.invoice_order(invoice_id)):
            self._core(lambda: self.core.set_invoice_status(invoice_id, status))

    # Rules

    def _check_over_receipt(self, item: OrderItem, quantity: Decimal) -> None:
        received = self.received(item)
        if received + quantity > item.quantity:
            receivable = max(item.quantity - received, Decimal(0))
            raise Blocked(
                BY_ID["S1"].code,
                f"line {item.seq}: {num(received)} of {num(item.quantity)} received, {num(quantity)} more is too many",
                details={
                    "line": item.seq,
                    "ordered": num(item.quantity),
                    "received": num(received),
                    "receivable": num(receivable),
                },
                next_steps=[f"receive at most {num(receivable)}", "report the extra quantity to a person"],
            )

    # Reading, under the lock

    @contextmanager
    def locked(self, order_id: int) -> Iterator[OrderHeader]:
        """The order's row lock, held until the caller's transaction ends. Rules read state only after it."""
        found = self.session.scalars(select(OrderHeader.id).where(OrderHeader.id == order_id).with_for_update()).first()
        if found is None:
            raise Problem("NOT_FOUND", f"order {order_id}")
        self.session.expire_all()
        yield self.session.get_one(OrderHeader, order_id)

    def order_item(self, order_id: int, line: str) -> OrderItem:
        item = self.session.get(OrderItem, (order_id, line))
        if item is None:
            raise Problem("NOT_FOUND", f"order {order_id} has no line {line}")
        return item

    def invoice_order(self, invoice_id: int) -> int:
        order_id = self.session.scalars(select(Invoice.order_id).where(Invoice.id == invoice_id)).first()
        if order_id is None:
            raise Problem("NOT_FOUND", f"invoice {invoice_id}")
        return order_id

    def received(self, item: OrderItem) -> Decimal:
        query = select(func.coalesce(func.sum(ShipmentReceipt.accepted), 0)).where(
            ShipmentReceipt.order_id == item.order_id, ShipmentReceipt.order_item_seq == item.seq
        )
        return Decimal(self.session.scalar(query))

    def _core[T](self, action: Callable[[], T]) -> T:
        try:
            return action()
        except (Refused, NotRecorded) as e:
            raise from_core(e) from None
