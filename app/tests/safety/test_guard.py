import pytest

from legacy_parity_app.safety.errors import Blocked, Problem

from .helpers import D, invoices, item, line, received, shipped, status, unit_costs


def test_s1_refuses_more_than_ordered(guard):
    o = shipped(guard)
    guard.receive(o, "00001", D("6"))
    with pytest.raises(Blocked) as e:
        guard.receive(o, "00001", D("6"))
    assert e.value.code == "OVER_RECEIPT"
    assert e.value.details == {"line": "00001", "ordered": "10", "received": "6", "receivable": "4"}
    assert received(guard, o) == D("6")


def test_s1_allows_up_to_ordered(guard):
    o = shipped(guard)
    guard.receive(o, "00001", D("6"))
    guard.receive(o, "00001", D("4"))
    assert status(guard, o) == "ORDER_COMPLETED"
    assert len(invoices(guard, o)) == 1


def test_s1_off_lets_the_core_raise_the_order(guard_off):
    o = shipped(guard_off)
    guard_off.receive(o, "00001", D("12"))
    assert item(guard_off, o).quantity == D("12")


def test_core_refusal_becomes_a_problem(guard):
    o = shipped(guard)
    with pytest.raises(Problem) as e:
        guard.receive(o, "00001", D("0"))
    assert type(e.value) is Problem and e.value.code == "NOTHING_TO_RECEIVE" and not e.value.retryable


def test_not_recorded_becomes_not_supported(guard):
    with pytest.raises(Problem) as e:
        guard.create_order([line(product="GZ-9999")])
    assert e.value.code == "NOT_SUPPORTED"


def test_unknown_order_is_not_found(guard):
    with pytest.raises(Problem) as e:
        guard.receive(999999, "00001", D("1"))
    assert type(e.value) is Problem and e.value.code == "NOT_FOUND"


def test_unknown_line_is_not_found(guard):
    o = shipped(guard)
    with pytest.raises(Problem) as e:
        guard.receive(o, "00009", D("1"))
    assert e.value.code == "NOT_FOUND"


def test_unit_cost_defaults_to_the_order_price(guard):
    o = shipped(guard)
    guard.receive(o, "00001", D("10"))
    assert unit_costs(guard) == [D("20")]


def test_receipt_uses_the_orders_shipment(guard):
    o = shipped(guard)
    guard.receive(o, "00001", D("10"))
    assert invoices(guard, o)[0].shipment_id is not None


def test_receipt_without_a_shipment(guard):
    o = guard.create_order([line()])
    guard.approve_order(o)
    guard.receive(o, "00001", D("10"))
    assert status(guard, o) == "ORDER_COMPLETED" and invoices(guard, o) == []
