import pytest

from legacy_parity.core.errors import NotRecorded, Refused
from legacy_parity.core.models import OrderHeader, OrderItem, OrderShipment, Shipment, ShipmentItem

from .helpers import D, items, line, one, order, rows  # noqa: F401

TWO_LINES = [line(), line("00002", "GZ-2644", "5", "30")]


def refused(code):
    return pytest.raises(Refused, match=f"^{code}")


def set_status(core, order_id, status):
    order(core, order_id).status_id = status
    core.session.flush()


def test_new_order(core):
    o = core.create_order(TWO_LINES)
    assert (order(core, o).status_id, order(core, o).grand_total) == ("ORDER_CREATED", D("350.00"))
    assert [(i.seq, i.product_id, i.quantity, i.unit_price, i.status_id) for i in items(core, o)] == [
        ("00001", "GZ-1000", D("10"), D("20"), "ITEM_CREATED"),
        ("00002", "GZ-2644", D("5"), D("30"), "ITEM_CREATED"),
    ]


def test_total_rounds_each_line_then_sums(core):
    third = {"quantity": "3", "price": "33.333"}
    assert order(core, core.create_order([line(**third)])).grand_total == D("100.00")
    # 1 x 0.005 is 0.01 a line; three of them are 0.03, though 3 x 0.005 is 0.015
    small = [line(f"0000{n}", quantity="1", price="0.005") for n in (1, 2, 3)]
    assert order(core, core.create_order(small)).grand_total == D("0.03")


def test_price_rounds_to_three_decimals(core):
    o = core.create_order([line(price="33.3335")])
    assert items(core, o)[0].unit_price == D("33.334")


def test_approve_moves_order_and_items(core):
    o = core.create_order(TWO_LINES)
    core.approve_order(o)
    assert order(core, o).status_id == "ORDER_APPROVED"
    assert {i.status_id for i in items(core, o)} == {"ITEM_APPROVED"}


def test_approve_twice_is_accepted_without_effect(core):
    o = core.create_order([line()])
    core.approve_order(o)
    items(core, o)[0].status_id = "ITEM_COMPLETED"
    core.approve_order(o)
    assert items(core, o)[0].status_id == "ITEM_COMPLETED"


def test_approve_from_completed_is_not_recorded(core):
    o = core.create_order([line()])
    set_status(core, o, "ORDER_COMPLETED")
    with pytest.raises(NotRecorded):
        core.approve_order(o)
    assert order(core, o).status_id == "ORDER_COMPLETED"


def test_approve_from_rejected_is_refused(core):
    o = core.create_order([line()])
    set_status(core, o, "ORDER_REJECTED")
    with refused("INVALID_STATUS_CHANGE"):
        core.approve_order(o)


def test_shipment_copies_approved_items(core):
    o = core.create_order(TWO_LINES)
    core.approve_order(o)
    s = core.create_shipment(o)
    assert (one(core, Shipment).id, one(core, Shipment).status_id) == (s, "PURCH_SHIP_SHIPPED")
    assert [(i.seq, i.product_id, i.quantity) for i in rows(core, ShipmentItem)] == [
        ("00001", "GZ-1000", D("10")),
        ("00002", "GZ-2644", D("5")),
    ]
    assert [(x.order_item_seq, x.shipment_item_seq, x.quantity) for x in rows(core, OrderShipment)] == [
        ("00001", "00001", D("10")),
        ("00002", "00002", D("5")),
    ]


def test_shipment_takes_only_approved_items(core):
    o = core.create_order(TWO_LINES)
    core.approve_order(o)
    items(core, o)[0].status_id = "ITEM_COMPLETED"
    core.create_shipment(o)
    assert [(i.seq, i.product_id) for i in rows(core, ShipmentItem)] == [("00001", "GZ-2644")]


def test_shipment_before_approval_refused(core):
    o = core.create_order([line()])
    with refused("NOTHING_TO_SHIP"):
        core.create_shipment(o)
    assert rows(core, Shipment) == []


def test_second_shipment_is_not_recorded(core):
    o = core.create_order([line()])
    core.approve_order(o)
    core.create_shipment(o)
    with pytest.raises(NotRecorded):
        core.create_shipment(o)
    assert len(rows(core, Shipment)) == 1


@pytest.mark.parametrize(
    "lines",
    [
        pytest.param([line(quantity="0")], id="no quantity"),
        pytest.param([line(quantity="-1")], id="negative quantity"),
        pytest.param([line(price="0")], id="no price"),
        pytest.param([line(price="-20")], id="negative price"),
        pytest.param([line(price="0.0004")], id="price rounds to nothing"),
        pytest.param([line(product="GZ-1005")], id="another product"),
        pytest.param([line(), line()], id="repeated sequence"),
        pytest.param([], id="no lines"),
        pytest.param([line(quantity="1000000000000")], id="quantity too large to store"),
        pytest.param([line(price="1000000000000000")], id="price too large to store"),
    ],
)
def test_unrecorded_orders(core, lines):
    with pytest.raises(NotRecorded):
        core.create_order(lines)
    assert rows(core, OrderHeader) == [] and rows(core, OrderItem) == []


def test_float_price_rejected(core):
    from legacy_parity.core.service import OrderLine

    with pytest.raises(TypeError):
        core.create_order([OrderLine("00001", "GZ-1000", D("10"), 20.0)])


def test_unknown_order_refused(core):
    for action in (core.approve_order, core.create_shipment):
        with refused("NOT_FOUND"):
            action(999999)


def test_approve_leaves_completed_and_cancelled_items(core):
    o = core.create_order([line(), line("00002", "GZ-2644", "5", "30"), line("00003", "GZ-2644", "1", "30")])
    first, _, third = items(core, o)
    first.status_id, third.status_id = "ITEM_COMPLETED", "ITEM_CANCELLED"
    core.session.flush()
    core.approve_order(o)
    assert [i.status_id for i in items(core, o)] == ["ITEM_COMPLETED", "ITEM_APPROVED", "ITEM_CANCELLED"]


def test_approve_skips_an_item_the_table_does_not_let_change(core):
    o = core.create_order([line(), line("00002", "GZ-2644", "5", "30")])
    items(core, o)[0].status_id = "ITEM_REJECTED"
    core.session.flush()
    core.approve_order(o)
    assert [i.status_id for i in items(core, o)] == ["ITEM_REJECTED", "ITEM_APPROVED"]


def test_item_received_before_approval_is_not_shipped(core):
    o = core.create_order([line(quantity="7"), line("00002", "GZ-2644", "3", "30")])
    core.receive(o, "00001", D("7"), D("20"), None)
    core.approve_order(o)
    core.create_shipment(o)
    assert [i.status_id for i in items(core, o)] == ["ITEM_COMPLETED", "ITEM_APPROVED"]
    assert [(i.product_id, i.quantity) for i in rows(core, ShipmentItem)] == [("GZ-2644", D("3"))]


def test_same_product_shares_one_shipment_item(core):
    o = core.create_order([line(quantity="7"), line("00002", quantity="3")])
    core.approve_order(o)
    core.create_shipment(o)
    assert [(i.seq, i.quantity) for i in rows(core, ShipmentItem)] == [("00001", D("10"))]
    assert [(x.order_item_seq, x.shipment_item_seq, x.quantity) for x in rows(core, OrderShipment)] == [
        ("00001", "00001", D("7")),
        ("00002", "00001", D("3")),
    ]
