import pytest

from legacy_parity.core.models import OrderHeader

from .conftest import ORDER, get, new_order, post, shipped_order

ENVELOPE = {"ok", "data", "warnings", "allowed_actions", "error", "request_id"}


def receive(api, o, quantity, **extra):
    return post(api, f"/orders/{o}/receipts", {"line": "00001", "quantity": quantity, **extra})


def test_clean_purchase_through_the_api(api):
    created = post(api, "/orders", ORDER)
    assert created.status_code == 201
    body = created.json()
    assert set(body) == ENVELOPE and body["ok"] is True and body["error"] is None
    assert created.headers["X-Request-Id"] == body["request_id"]
    o = body["data"]["id"]
    assert body["data"]["grand_total"] == "200.00" and body["data"]["status"] == "ORDER_CREATED"
    assert body["data"]["items"] == [
        {"line": "00001", "product": "GZ-1000", "quantity": "10", "unit_price": "20", "status": "ITEM_CREATED", "received": "0"}
    ]

    assert post(api, f"/orders/{o}/approve").json()["data"]["status"] == "ORDER_APPROVED"
    shipped = post(api, f"/orders/{o}/shipments")
    assert shipped.status_code == 201 and shipped.json()["data"]["shipment"]["status"] == "PURCH_SHIP_SHIPPED"
    done = receive(api, o, "10")
    assert done.status_code == 201
    data = done.json()["data"]
    assert data["status"] == "ORDER_COMPLETED" and data["items"][0]["received"] == "10"
    assert [i["status"] for i in data["invoices"]] == ["INVOICE_IN_PROCESS"]
    assert get(api, f"/orders/{o}").json()["data"] == data


def test_lines_are_numbered(api):
    body = {"lines": [ORDER["lines"][0], {"product": "GZ-2644", "quantity": "2", "unit_price": "7.5"}]}
    o = new_order(api, body)
    assert [i["line"] for i in get(api, f"/orders/{o}").json()["data"]["items"]] == ["00001", "00002"]


@pytest.mark.parametrize("field, value", [("unit_price", 20.1), ("quantity", 10), ("unit_price", "lots"), ("unit_price", "NaN")])
def test_money_must_be_a_decimal_string(api, engine, field, value):
    body = {"lines": [ORDER["lines"][0] | {field: value}]}
    response = post(api, "/orders", body)
    assert response.status_code == 422 and response.json()["error"]["code"] == "INVALID_REQUEST"
    with engine.connect() as connection:
        assert connection.execute(OrderHeader.__table__.select()).all() == []


@pytest.mark.parametrize("body", [{}, {"lines": []}, {"lines": [{"product": "GZ-1000"}]}, ORDER | {"extra": 1}])
def test_bad_body(api, body):
    assert post(api, "/orders", body).status_code == 422


def test_float_receipt_quantity_refused(api):
    o = shipped_order(api)
    assert receive(api, o, 10.0).status_code == 422


def test_over_receipt_is_409_with_details(api):
    o = shipped_order(api)
    receive(api, o, "6")
    response = receive(api, o, "6")
    assert response.status_code == 409
    error = response.json()["error"]
    assert error["code"] == "OVER_RECEIPT" and error["details"]["receivable"] == "4" and error["retryable"] is False
    assert error["next_steps"] and response.json()["ok"] is False and response.json()["data"] is None


def test_core_refusal_is_409(api):
    o = shipped_order(api)
    response = receive(api, o, "0")
    assert response.status_code == 409 and response.json()["error"]["code"] == "NOTHING_TO_RECEIVE"


def test_unknown_order_is_404(api):
    for response in (get(api, "/orders/999999"), post(api, "/orders/999999/approve")):
        assert response.status_code == 404 and response.json()["error"]["code"] == "NOT_FOUND"


@pytest.mark.parametrize("order_id", ["abc", "0", "99999999999"])
def test_bad_order_id_is_422(api, order_id):
    assert get(api, f"/orders/{order_id}").status_code == 422


def test_unknown_product_is_501(api):
    body = {"lines": [ORDER["lines"][0] | {"product": "GZ-9999"}]}
    response = post(api, "/orders", body)
    assert response.status_code == 501 and response.json()["error"]["code"] == "NOT_SUPPORTED"


def test_large_approval_is_202_held(api):
    o = new_order(api, {"lines": [ORDER["lines"][0] | {"quantity": "250"}]})
    response = post(api, f"/orders/{o}/approve")
    assert response.status_code == 202
    body = response.json()
    assert body["ok"] is False and body["error"]["code"] == "APPROVAL_LIMIT"
    assert isinstance(body["error"]["details"]["hold_id"], int)
    assert get(api, f"/orders/{o}").json()["data"]["status"] == "ORDER_CREATED"


def test_held_receipt_is_stored(api):
    o = shipped_order(api)
    first = receive(api, o, "10", unit_cost="25")
    second = receive(api, o, "10", unit_cost="25")
    assert first.status_code == second.status_code == 202
    assert first.json()["error"]["details"]["hold_id"] == second.json()["error"]["details"]["hold_id"]


def test_safety_off_lets_the_over_receipt_through(api_off):
    o = shipped_order(api_off)
    response = receive(api_off, o, "12")
    assert response.status_code == 201 and response.json()["data"]["items"][0]["quantity"] == "12"
