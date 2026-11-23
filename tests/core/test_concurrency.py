import threading
import time

from sqlalchemy import select, text

from legacy_parity.core.models import (
    Invoice,
    InvoiceItem,
    OrderHeader,
    OrderItem,
    Shipment,
    ShipmentItem,
    ShipmentReceipt,
)
from legacy_parity.core.service import Core

from .helpers import D, line


def waiting(session):
    query = "SELECT count(*) FROM pg_stat_activity WHERE wait_event_type = 'Lock' AND datname = current_database()"
    count = session.scalar(text(query))
    session.rollback()
    return count


def order_with_shipment(committed, reference):
    with committed.begin() as session:
        core = Core(session, reference)
        o = core.create_order([line()])
        core.approve_order(o)
        return o, core.create_shipment(o)


def receive_at_the_same_time(committed, reference, first, second):
    """`second` starts while `first` is done but not committed, in a session that has already read everything."""
    o, s = order_with_shipment(committed, reference)
    errors = []

    def run_second():
        try:
            with committed.begin() as session:
                read = [session.scalars(select(m)).all() for m in (OrderHeader, OrderItem, Shipment, ShipmentItem)]
                Core(session, reference).receive(o, "00001", D(second), D("20"), s)
                assert read  # keeps the objects in the session
        except Exception as e:  # shown by the assertion below
            errors.append(e)

    with committed() as watcher, committed.begin() as session:
        Core(session, reference).receive(o, "00001", D(first), D("20"), s)
        thread = threading.Thread(target=run_second)
        thread.start()
        deadline = time.monotonic() + 5
        while thread.is_alive() and not waiting(watcher) and time.monotonic() < deadline:
            time.sleep(0.02)
        was_waiting = thread.is_alive()
    thread.join(10)
    assert errors == [] and was_waiting


def test_concurrent_receipts_take_turns(committed, reference):
    receive_at_the_same_time(committed, reference, "4", "6")
    with committed() as session:
        assert [r.accepted for r in session.scalars(select(ShipmentReceipt).order_by(ShipmentReceipt.id))] == [D("4"), D("6")]
        assert session.scalars(select(OrderHeader.status_id)).all() == ["ORDER_COMPLETED"]
        assert session.scalars(select(Shipment.status_id)).all() == ["PURCH_SHIP_RECEIVED"]
        assert len(session.scalars(select(Invoice)).all()) == 1
        assert [i.quantity for i in session.scalars(select(InvoiceItem).order_by(InvoiceItem.seq))] == [D("4"), D("6")]


def test_waiting_receipt_sees_what_the_first_one_changed(committed, reference):
    receive_at_the_same_time(committed, reference, "12", "1")
    with committed() as session:
        assert session.scalars(select(OrderItem.quantity)).all() == [D("13")]
        assert session.scalars(select(ShipmentItem.quantity)).all() == [D("13")]
