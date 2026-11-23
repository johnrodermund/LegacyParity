from dataclasses import replace

import pytest

from legacy_parity.core import invoicing, rules
from legacy_parity.core.errors import NotRecorded, Refused
from legacy_parity.core.models import (
    AcctgTrans,
    InventoryItem,
    Invoice,
    InvoiceItem,
    OrderItemBilling,
    OrderShipment,
    Shipment,
    ShipmentItem,
    ShipmentReceipt,
)

from .helpers import D, billed, items, ledger, line, one, order, receipt_posting, receive, rows, shipped


def test_full_receipt(core):
    o, s = shipped(core)
    receive(core, o, s, "10")
    assert (order(core, o).status_id, items(core, o)[0].status_id) == ("ORDER_COMPLETED", "ITEM_COMPLETED")
    assert one(core, Shipment).status_id == "PURCH_SHIP_RECEIVED"
    assert one(core, Invoice).status_id == "INVOICE_IN_PROCESS"
    assert billed(core) == [("00001", D("10"), D("20"))]
    assert one(core, InvoiceItem).type_id == "PINV_FPROD_ITEM"
    assert ledger(core) == [receipt_posting("200.00")]
    assert [(i.quantity_on_hand, i.unit_cost) for i in rows(core, InventoryItem)] == [(D("10"), D("20"))]
    r = one(core, ShipmentReceipt)
    assert (r.accepted, r.rejected, r.shipment_id) == (D("10"), D("0"), s)


def test_partial_receipt(core):
    o, s = shipped(core)
    receive(core, o, s, "4")
    assert (order(core, o).status_id, items(core, o)[0].status_id) == ("ORDER_APPROVED", "ITEM_APPROVED")
    assert one(core, Shipment).status_id == "PURCH_SHIP_SHIPPED"
    assert rows(core, Invoice) == []
    assert ledger(core) == [receipt_posting("80.00")]


def test_second_receipt_bills_both(core):
    o, s = shipped(core)
    receive(core, o, s, "4")
    receive(core, o, s, "6")
    assert billed(core) == [("00001", D("4"), D("20")), ("00002", D("6"), D("20"))]
    receipts = [r.id for r in rows(core, ShipmentReceipt)]
    assert [(b.order_item_seq, b.receipt_id) for b in rows(core, OrderItemBilling)] == [("00001", r) for r in receipts]


def test_over_receipt_keeps_shipment_shipped(core):
    o, s = shipped(core)
    receive(core, o, s, "12")
    assert (items(core, o)[0].quantity, order(core, o).grand_total) == (D("12"), D("200.00"))
    assert (order(core, o).status_id, one(core, Shipment).status_id) == ("ORDER_COMPLETED", "PURCH_SHIP_SHIPPED")
    assert one(core, ShipmentItem).quantity == D("12") == one(core, OrderShipment).quantity
    assert rows(core, Invoice) == []
    assert ledger(core) == [receipt_posting("240.00")]


def test_receipt_cost_rewrites_price_after_invoicing(core):
    o, s = shipped(core)
    receive(core, o, s, "10", cost="25")
    assert (items(core, o)[0].unit_price, order(core, o).grand_total) == (D("25"), D("200.00"))
    assert billed(core) == [("00001", D("10"), D("20"))]
    assert ledger(core) == [receipt_posting("250.00")]


def test_a_receipt_is_billed_once(core, reference):
    o, s = shipped(core)
    receive(core, o, s, "10")
    items(core, o)[0].quantity = D("12")  # so the line would still allow 2
    core.session.flush()
    invoicing.create_invoice(core.session, reference, one(core, Shipment))
    assert billed(core) == [("00001", D("10"), D("20"))]


def test_receive_without_shipment(core):
    o = core.create_order([line()])
    core.approve_order(o)
    receive(core, o, None, "10")
    assert order(core, o).status_id == "ORDER_COMPLETED"
    assert rows(core, Invoice) == []
    assert one(core, ShipmentReceipt).shipment_id is None


def test_receive_before_approval_completes(core):  # though the status table has no such change
    o = core.create_order([line()])
    receive(core, o, None, "10")
    assert (order(core, o).status_id, items(core, o)[0].status_id) == ("ORDER_COMPLETED", "ITEM_COMPLETED")


def test_two_lines_complete_separately(core):
    o, s = shipped(core, line(), line("00002", "GZ-2644", "5", "30"))
    receive(core, o, s, "10")
    assert [i.status_id for i in items(core, o)] == ["ITEM_COMPLETED", "ITEM_APPROVED"]
    assert order(core, o).status_id == "ORDER_APPROVED"
    assert one(core, Shipment).status_id == "PURCH_SHIP_SHIPPED"
    receive(core, o, s, "5", cost="30", seq="00002")
    assert order(core, o).status_id == "ORDER_COMPLETED"
    assert billed(core) == [("00001", D("10"), D("20")), ("00002", D("5"), D("30"))]
    assert ledger(core) == [receipt_posting("200.00"), receipt_posting("150.00")]


def test_same_product_on_two_lines_is_compared_by_product(core):
    o, s = shipped(core, line(), line("00002", "GZ-1000", "5", "20"))
    receive(core, o, s, "5")
    receive(core, o, s, "10", seq="00002")
    assert one(core, Shipment).status_id == "PURCH_SHIP_RECEIVED"  # 15 shipped, 15 received
    assert [i.status_id for i in items(core, o)] == ["ITEM_APPROVED", "ITEM_COMPLETED"]
    assert billed(core) == [("00001", D("5"), D("20")), ("00002", D("5"), D("20"))]  # 10 received, 5 ordered
    # one shipment item for the product; the extra 5 of line 2 go to it and to line 2's order shipment
    assert [i.quantity for i in rows(core, ShipmentItem)] == [D("20")]
    assert [x.quantity for x in rows(core, OrderShipment)] == [D("10"), D("10")]


def test_receipt_after_completion_is_accepted(core):
    o, s = shipped(core)
    receive(core, o, s, "10")
    receive(core, o, s, "1")
    assert items(core, o)[0].quantity == D("11")
    assert one(core, ShipmentItem).quantity == D("11")
    assert len(rows(core, Invoice)) == 1


def test_receipt_posts_the_inventory_cost_at_ledger_scale(core):
    o, s = shipped(core, line(quantity="3", price="33.333"))
    receive(core, o, s, "3", cost="33.333")
    assert ledger(core) == [receipt_posting("100.00")]


@pytest.mark.parametrize("quantity", ["0", "-1"])
def test_nothing_to_receive_refused(core, quantity):
    o, s = shipped(core)
    with pytest.raises(Refused, match="^NOTHING_TO_RECEIVE"):
        receive(core, o, s, quantity)
    assert rows(core, ShipmentReceipt) == []


def test_unknown_line_zero_cost_and_foreign_shipment_not_recorded(core):
    o, s = shipped(core)
    _, other = shipped(core)
    for args in ({"seq": "00009"}, {"cost": "0"}, {"cost": "-1"}, {"cost": "0.0000001"}):
        with pytest.raises(NotRecorded):
            receive(core, o, s, "10", **args)
    for shipment, quantity in ((other, "10"), (999999, "10"), (s, "0.0000001"), (s, "1000000000000")):
        with pytest.raises(NotRecorded):
            receive(core, o, shipment, quantity)
    assert rows(core, ShipmentReceipt) == []


def test_unknown_order_refused(core):
    with pytest.raises(Refused, match="^NOT_FOUND"):
        receive(core, 999999, None, "10")


def test_float_quantity_rejected(core):
    o, s = shipped(core)
    with pytest.raises(TypeError):
        core.receive(o, "00001", 10.0, D("20"), s)


def test_failure_in_a_late_rule_leaves_nothing(core, monkeypatch):
    def fail(*_):
        raise RuntimeError("late")

    o, s = shipped(core)
    monkeypatch.setitem(rules.ALL, "R5", replace(rules.ALL["R5"], run=fail))
    with pytest.raises(RuntimeError, match="late"):
        receive(core, o, s, "10")
    for model in (ShipmentReceipt, InventoryItem, Invoice, AcctgTrans):
        assert rows(core, model) == [], model
    assert (order(core, o).status_id, one(core, Shipment).status_id) == ("ORDER_APPROVED", "PURCH_SHIP_SHIPPED")


def test_receiving_one_line_of_a_shared_shipment_item(core):
    o, s = shipped(core, line(quantity="7"), line("00002", quantity="3"))
    receive(core, o, s, "5", seq="00002")
    assert [i.quantity for i in rows(core, ShipmentItem)] == [D("12")]
    assert [x.quantity for x in rows(core, OrderShipment)] == [D("7"), D("5")]
