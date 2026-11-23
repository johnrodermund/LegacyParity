"""Run a scenario on the core, as `recorder/ParityRecorder.groovy` runs it on OFBiz, and capture the same events."""

from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from legacy_parity.core.errors import NotRecorded, Refused
from legacy_parity.core.models import (
    AcctgTrans,
    AcctgTransEntry,
    InventoryItem,
    Invoice,
    InvoiceItem,
    OrderHeader,
    OrderItem,
    OrderItemBilling,
    Shipment,
    ShipmentItem,
    ShipmentReceipt,
)
from legacy_parity.core.reference import Reference
from legacy_parity.core.service import Core, OrderLine
from legacy_parity.scenarios import Action, Scenario


def replay(scenario: Scenario, session: Session, reference: Reference) -> list[dict]:
    return _Replay(scenario, session, reference).run()


class _Replay:
    def __init__(self, scenario: Scenario, session: Session, reference: Reference):
        self.scenario = scenario
        self.session = session
        self.core = Core(session, reference)
        self.order_id: int | None = None
        self.shipment_id: int | None = None
        self.seen = set(session.scalars(select(AcctgTrans.id)))

    def run(self) -> list[dict]:
        return [
            {
                "scenario": self.scenario.id,
                "index": index,
                "action": action.do,
                "outcome": self.outcome(action),
                "state": self.state(),
                "ledger": self.new_transactions(),
            }
            for index, action in enumerate(self.scenario.actions)
        ]

    # Actions

    def outcome(self, action: Action) -> str:
        """Anything but the core's two refusals is a bug, and propagates."""
        try:
            getattr(self, action.do)(**action.args)
        except Refused:
            return "refused"
        except NotRecorded:
            return "not recorded"
        return "ok"

    def create_order(self) -> None:
        lines = [OrderLine(x.seq, x.product, Decimal(x.qty), Decimal(x.price)) for x in self.scenario.lines]
        self.order_id = self.core.create_order(lines)

    def approve_order(self) -> None:
        self.core.approve_order(self._order())

    def create_shipment(self) -> None:
        self.shipment_id = None  # as the recorder: the last attempt's shipment, nothing if it was refused
        self.shipment_id = self.core.create_shipment(self._order())

    def receive(self, line: str, qty: str, cost: str) -> None:
        if self.order_id is None:
            raise NotRecorded("receiving without an order")  # OFBiz would make a receipt without one
        self.core.receive(self._order(), line, Decimal(qty), Decimal(cost), self.shipment_id)

    def edit_invoice_item(self, invoice: str, item: str, price: str) -> None:
        invoice_id = self._invoice(invoice)
        seqs = [i.seq for i in self._rows(InvoiceItem, InvoiceItem.seq, invoice_id=invoice_id)]
        if int(item) > len(seqs):
            raise Refused("NOT_FOUND", f"item {item}")
        self.core.edit_invoice_item(invoice_id, seqs[int(item) - 1], Decimal(price))

    def set_invoice_status(self, invoice: str, status: str) -> None:
        self.core.set_invoice_status(self._invoice(invoice), status)

    def _order(self) -> int:
        if self.order_id is None:
            raise Refused("NOT_FOUND", "no order")
        return self.order_id

    def _invoice_ids(self) -> list[int]:
        query = select(OrderItemBilling.invoice_id).where(OrderItemBilling.order_id == self.order_id).distinct()
        return sorted(self.session.scalars(query))

    def _invoice(self, position: str) -> int:
        ids = self._invoice_ids()
        if int(position) > len(ids):
            raise Refused("NOT_FOUND", f"invoice {position}")
        return ids[int(position) - 1]

    # Capture

    def _rows(self, model, order_by, **where) -> list:
        return list(self.session.scalars(select(model).filter_by(**where).order_by(order_by)))

    def state(self) -> dict:
        self.session.expire_all()
        if self.order_id is None:
            return {"order": None, "items": [], "shipments": [], "receipts": [], "inventory": [], "invoices": []}
        order = self.session.get_one(OrderHeader, self.order_id)
        receipts = self._rows(ShipmentReceipt, ShipmentReceipt.id, order_id=self.order_id)
        return {
            "order": {"statusId": order.status_id, "grandTotal": str(order.grand_total)},
            "items": [
                {
                    "orderItemSeqId": i.seq,
                    "quantity": str(i.quantity),
                    "unitPrice": str(i.unit_price),
                    "statusId": i.status_id,
                }
                for i in self._rows(OrderItem, OrderItem.seq, order_id=self.order_id)
            ],
            "shipments": [
                {
                    "shipmentId": str(s.id),
                    "shipmentTypeId": "PURCHASE_SHIPMENT",
                    "statusId": s.status_id,
                    "items": [
                        {"shipmentItemSeqId": i.seq, "quantity": str(i.quantity)}
                        for i in self._rows(ShipmentItem, ShipmentItem.seq, shipment_id=s.id)
                    ],
                }
                for s in self._rows(Shipment, Shipment.id, order_id=self.order_id)
            ],
            "receipts": [
                {
                    "receiptId": str(r.id),
                    "shipmentId": None if r.shipment_id is None else str(r.shipment_id),
                    "orderItemSeqId": r.order_item_seq,
                    "quantityAccepted": str(r.accepted),
                    "quantityRejected": str(r.rejected),
                }
                for r in receipts
            ],
            "inventory": [
                {
                    "inventoryItemId": str(i.id),
                    "quantityOnHandTotal": str(i.quantity_on_hand),
                    "unitCost": str(i.unit_cost),
                }
                for i in (self.session.get_one(InventoryItem, r.inventory_item_id) for r in receipts)
            ],
            "invoices": [self._invoice_state(self.session.get_one(Invoice, id_)) for id_ in self._invoice_ids()],
        }

    def _invoice_state(self, invoice: Invoice) -> dict:
        return {
            "invoiceId": str(invoice.id),
            "invoiceTypeId": "PURCHASE_INVOICE",
            "statusId": invoice.status_id,
            "items": [
                {
                    "invoiceItemSeqId": i.seq,
                    "invoiceItemTypeId": i.type_id,
                    "quantity": str(i.quantity),
                    "amount": str(i.amount),
                }
                for i in self._rows(InvoiceItem, InvoiceItem.seq, invoice_id=invoice.id)
            ],
        }

    def new_transactions(self) -> list[dict]:
        """Whatever the core added, for any order: a stray posting is a difference too."""
        new = [t for t in self._rows(AcctgTrans, AcctgTrans.id) if t.id not in self.seen]
        self.seen |= {t.id for t in new}
        return [
            {
                "acctgTransTypeId": t.type_id,
                "isPosted": "Y" if t.is_posted else "N",
                "entries": [
                    {
                        "debitCreditFlag": e.flag,
                        "glAccountTypeId": e.gl_account_type_id,
                        "glAccountId": e.gl_account_id,
                        "amount": str(e.amount),
                    }
                    for e in self._rows(AcctgTransEntry, AcctgTransEntry.seq, trans_id=t.id)
                ],
            }
            for t in new
        ]
