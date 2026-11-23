from .conftest import APPROVER, ORDER, RECEIVER, get, new_order, post


def actions(response):
    return response.json()["allowed_actions"]


def test_allowed_actions_follow_the_purchase(api):
    created = post(api, "/orders", ORDER)
    assert actions(created) == ["approve_order"]
    o = created.json()["data"]["id"]
    assert actions(post(api, f"/orders/{o}/approve")) == ["create_shipment", "receive", "record_vendor_invoice"]
    assert actions(post(api, f"/orders/{o}/shipments")) == ["receive", "record_vendor_invoice"]
    partly = post(api, f"/orders/{o}/receipts", {"line": "00001", "quantity": "4"})
    assert actions(partly) == ["receive", "record_vendor_invoice"]
    received = post(api, f"/orders/{o}/receipts", {"line": "00001", "quantity": "6"})
    assert actions(received) == ["record_vendor_invoice", "edit_invoice_item"]
    invoice = received.json()["data"]["invoices"][0]["id"]
    vendor = {"vendor_reference": "V", "lines": [{"line": "00001", "quantity": "10", "unit_price": "20"}]}
    post(api, f"/orders/{o}/vendor-invoices", vendor)
    assert actions(get(api, f"/invoices/{invoice}")) == ["record_vendor_invoice", "match_invoice", "edit_invoice_item"]
    matched = post(api, f"/invoices/{invoice}/match")
    assert actions(matched) == ["record_vendor_invoice", "match_invoice", "edit_invoice_item", "mark_invoice_ready"]
    assert actions(post(api, f"/invoices/{invoice}/ready")) == ["record_vendor_invoice"]


def test_allowed_actions_respect_scope(api):
    o = new_order(api)
    assert actions(get(api, f"/orders/{o}", token=RECEIVER)) == []
    post(api, f"/orders/{o}/approve")
    assert actions(get(api, f"/orders/{o}", token=RECEIVER)) == ["create_shipment", "receive"]


def test_approver_sees_holds_on_the_order(api):
    o = new_order(api, {"lines": [ORDER["lines"][0] | {"quantity": "250"}]})
    post(api, f"/orders/{o}/approve")
    assert actions(get(api, f"/orders/{o}", token=APPROVER)) == ["release_hold", "reject_hold"]
    assert actions(get(api, f"/orders/{o}")) == ["approve_order"]


def test_safety_off_offers_ready_without_a_match_and_receiving_beyond(api_off):
    o = new_order(api_off)
    post(api_off, f"/orders/{o}/approve")
    post(api_off, f"/orders/{o}/shipments")
    received = post(api_off, f"/orders/{o}/receipts", {"line": "00001", "quantity": "10"})
    assert actions(received) == ["record_vendor_invoice", "edit_invoice_item", "mark_invoice_ready"]


def test_errors_carry_no_actions(api):
    assert actions(get(api, "/orders/999999")) == []
