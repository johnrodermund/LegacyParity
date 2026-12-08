import threading
import time

from sqlalchemy import select, text

from legacy_parity.core.models import OrderHeader, ShipmentReceipt

from .conftest import ORDER, RECEIVER, auth, make_client, new_order, post, shipped_order


def count(engine, model):
    with engine.connect() as connection:
        return len(connection.execute(select(model.__table__)).all())


def test_post_without_key_is_400(api, engine):
    response = post(api, "/orders", ORDER, key=None)
    assert response.status_code == 400 and response.json()["error"]["code"] == "IDEMPOTENCY_KEY_REQUIRED"
    assert count(engine, OrderHeader) == 0


def test_patch_without_key_is_400(api):
    response = api.patch("/invoices/1/items/00001", json={"amount": "20"}, headers=auth())
    assert response.status_code == 400


def test_same_key_same_body_replays(api, engine):
    first = post(api, "/orders", ORDER, key="k1")
    second = post(api, "/orders", ORDER, key="k1")
    assert first.status_code == second.status_code == 201
    assert second.json() == first.json()
    assert second.headers["Idempotent-Replay"] == "true"
    assert count(engine, OrderHeader) == 1


def test_same_key_other_body_is_422(api, engine):
    post(api, "/orders", ORDER, key="k1")
    other = {"lines": [ORDER["lines"][0] | {"quantity": "11"}]}
    response = post(api, "/orders", other, key="k1")
    assert response.status_code == 422 and response.json()["error"]["code"] == "IDEMPOTENCY_KEY_REUSED"
    assert count(engine, OrderHeader) == 1


def test_same_key_on_another_path_is_422(api):
    o = shipped_order(api)
    post(api, f"/orders/{o}/receipts", {"line": "00001", "quantity": "1"}, key="k2")
    assert post(api, f"/orders/{o}/approve", key="k2").status_code == 422


def test_a_refused_request_can_be_retried_with_its_key(api, engine):
    o = shipped_order(api)
    refused = post(api, f"/orders/{o}/receipts", {"line": "00001", "quantity": "11"}, key="k3")
    assert refused.status_code == 409
    fixed = post(api, f"/orders/{o}/receipts", {"line": "00001", "quantity": "10"}, key="k4")
    assert fixed.status_code == 201
    again = post(api, f"/orders/{o}/receipts", {"line": "00001", "quantity": "11"}, key="k3")
    assert again.status_code == 409  # not stored: run again, and refused again


def test_a_hold_is_replayed(api):
    o = shipped_order(api)
    first = post(api, f"/orders/{o}/receipts", {"line": "00001", "quantity": "10", "unit_cost": "25"}, key="k5")
    second = post(api, f"/orders/{o}/receipts", {"line": "00001", "quantity": "10", "unit_cost": "25"}, key="k5")
    assert first.status_code == second.status_code == 202 and first.json() == second.json()


def waiting(connection):
    """Fresh each call: pg_stat_activity is a snapshot per transaction."""
    query = "SELECT count(*) FROM pg_stat_activity WHERE wait_event_type = 'Lock' AND datname = current_database()"
    count = connection.execute(text(query)).scalar()
    connection.rollback()
    return count


def test_same_key_at_once_has_one_effect(api, engine, reference):
    o = shipped_order(api)
    body = {"line": "00001", "quantity": "10"}
    responses = []

    def send():
        with make_client(engine, reference) as client:
            responses.append(post(client, f"/orders/{o}/receipts", body, key="same"))

    with engine.connect() as blocker, engine.connect() as watcher:
        lock = blocker.begin()
        blocker.execute(text("SELECT id FROM order_header WHERE id = :id FOR UPDATE"), {"id": o})
        threads = [threading.Thread(target=send) for _ in range(2)]
        for thread in threads:
            thread.start()
        deadline = time.monotonic() + 10
        while waiting(watcher) < 2 and time.monotonic() < deadline:
            time.sleep(0.05)
        both_waited = waiting(watcher) >= 2
        lock.rollback()
        for thread in threads:
            thread.join(20)

    assert both_waited
    assert [r.status_code for r in responses] == [201, 201]
    assert responses[0].json() == responses[1].json()
    assert count(engine, ShipmentReceipt) == 1


def test_keys_are_per_caller(api):
    o = new_order(api)
    post(api, f"/orders/{o}/approve", key="shared")
    shipped = post(api, f"/orders/{o}/shipments", token=RECEIVER, key="shared")
    assert shipped.status_code == 201
