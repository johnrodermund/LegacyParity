"""The core's actions. Each is all or nothing; the caller owns the outer transaction and commits it."""

from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from legacy_parity.core import invoicing, orders, receiving
from legacy_parity.core.errors import Refused
from legacy_parity.core.models import Invoice, OrderHeader
from legacy_parity.core.orders import OrderLine
from legacy_parity.core.reference import Reference

__all__ = ["Core", "OrderLine"]


class Core:
    def __init__(self, session: Session, reference: Reference):
        self.session = session
        self.reference = reference

    def create_order(self, lines: Sequence[OrderLine]) -> int:
        with self.session.begin_nested():
            return orders.create_order(self.session, self.reference, lines).id

    def approve_order(self, order_id: int) -> None:
        with self._locked(order_id) as order:
            orders.approve(self.session, self.reference, order)

    def create_shipment(self, order_id: int) -> int:
        with self._locked(order_id) as order:
            return orders.ship(self.session, order).id

    def receive(self, order_id: int, seq: str, quantity: Decimal, unit_cost: Decimal, shipment_id: int | None) -> int:
        with self._locked(order_id) as order:
            return receiving.receive(self.session, self.reference, order, seq, quantity, unit_cost, shipment_id).id

    def edit_invoice_item(self, invoice_id: int, seq: str, amount: Decimal) -> None:
        with self._locked_invoice(invoice_id) as invoice:
            invoicing.edit_item(self.session, invoice, seq, amount)

    def set_invoice_status(self, invoice_id: int, status_id: str) -> None:
        with self._locked_invoice(invoice_id) as invoice:
            invoicing.set_status(self.session, self.reference, invoice, status_id)

    @contextmanager
    def _locked_invoice(self, invoice_id: int) -> Iterator[Invoice]:
        order_id = self.session.scalars(select(Invoice.order_id).where(Invoice.id == invoice_id)).first()
        if order_id is None:
            raise Refused("NOT_FOUND", f"invoice {invoice_id}")
        with self._locked(order_id):
            yield self.session.get_one(Invoice, invoice_id)

    @contextmanager
    def _locked(self, order_id: int) -> Iterator[OrderHeader]:
        """One action at a time per order: the lock lasts until the caller's transaction ends."""
        with self.session.begin_nested():
            found = self.session.scalars(select(OrderHeader.id).where(OrderHeader.id == order_id).with_for_update()).first()
            if found is None:
                raise Refused("NOT_FOUND", f"order {order_id}")
            # Whatever this session read before it got the lock may be out of date.
            self.session.expire_all()
            yield self.session.get_one(OrderHeader, order_id)
