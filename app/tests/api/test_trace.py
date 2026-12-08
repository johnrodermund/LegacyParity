import pytest
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from sqlalchemy import func, select

from legacy_parity_app.safety.models import RequestLog

from ..conftest import empty
from .conftest import APPROVER, ORDER, auth, get, make_client, new_order, post, shipped_order

VENDOR = {"vendor_reference": "V", "lines": [{"line": "00001", "quantity": "10", "unit_price": "20"}]}


@pytest.fixture
def traced(engine, reference):
    empty(engine)
    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    with make_client(engine, reference, tracer_provider=provider) as client:
        yield client, exporter
    empty(engine)


def trace(api, o):
    response = get(api, f"/orders/{o}/trace")
    assert response.status_code == 200
    return response.json()["data"]["requests"]


def test_trace_lists_each_request_with_its_ledger(api):
    o = shipped_order(api)
    received = post(api, f"/orders/{o}/receipts", {"line": "00001", "quantity": "10"})
    invoice = received.json()["data"]["invoices"][0]["id"]
    post(api, f"/orders/{o}/vendor-invoices", VENDOR)
    post(api, f"/invoices/{invoice}/match")
    ready = post(api, f"/invoices/{invoice}/ready")
    entries = trace(api, o)
    paths = [(e["method"], e["path"]) for e in entries]
    assert paths == [
        ("POST", "/orders"),
        ("POST", f"/orders/{o}/approve"),
        ("POST", f"/orders/{o}/shipments"),
        ("POST", f"/orders/{o}/receipts"),
        ("POST", f"/orders/{o}/vendor-invoices"),
        ("POST", f"/invoices/{invoice}/match"),
        ("POST", f"/invoices/{invoice}/ready"),
    ]
    assert [len(e["ledger"]) for e in entries] == [0, 0, 0, 1, 0, 0, 1]
    assert entries[3]["request_id"] == received.json()["request_id"]
    assert entries[-1]["request_id"] == ready.json()["request_id"]
    assert all(e["actor"] == "agent" and e["status"] in (200, 201) for e in entries)


def test_trace_records_refusals_and_holds(api):
    o = shipped_order(api)
    post(api, f"/orders/{o}/receipts", {"line": "00001", "quantity": "11"})
    post(api, f"/orders/{o}/receipts", {"line": "00001", "quantity": "10", "unit_cost": "25"})
    entries = trace(api, o)
    assert [(e["status"], e["error_code"]) for e in entries[-2:]] == [(409, "OVER_RECEIPT"), (202, "PRICE_CHANGE_NEEDS_APPROVAL")]


def test_trace_follows_an_approvers_release(api):
    o = new_order(api, {"lines": [ORDER["lines"][0] | {"quantity": "250"}]})
    hold_id = post(api, f"/orders/{o}/approve").json()["error"]["details"]["hold_id"]
    post(api, f"/holds/{hold_id}/release", token=APPROVER)
    assert [(e["actor"], e["path"]) for e in trace(api, o)][-1] == ("approver", f"/holds/{hold_id}/release")


def test_dry_runs_and_reads_of_other_orders_are_not_in_the_trace(api, engine):
    o = shipped_order(api)
    post(api, f"/orders/{o}/receipts?dry_run=true", {"line": "00001", "quantity": "10"}, key=None)
    assert [e["path"] for e in trace(api, o)][-1] == f"/orders/{o}/shipments"


def test_unknown_order_trace_is_404(api):
    assert get(api, "/orders/999999/trace").status_code == 404


def test_unauthenticated_requests_are_logged(api, engine):
    api.get("/orders/1")
    with engine.connect() as connection:
        actors = connection.execute(select(RequestLog.actor, RequestLog.status_code)).all()
    assert actors == [(None, 401)]


def test_spans_share_the_request_id(traced):
    api, exporter = traced
    o = shipped_order(api)
    response = post(api, f"/orders/{o}/receipts", {"line": "00001", "quantity": "10"})
    spans = {s.name: s for s in exporter.get_finished_spans() if s.attributes.get("parity.request_id") == response.json()["request_id"]}
    server, guard = spans["POST /orders/{order_id}/receipts"], spans["guard.receive"]
    assert guard.context.trace_id == server.context.trace_id and guard.parent.span_id == server.context.span_id
    assert len(guard.attributes["parity.ledger_trans_ids"]) == 1


def test_incoming_traceparent_is_the_parent(traced):
    api, exporter = traced
    trace_id = "0af7651916cd43dd8448eb211c80319c"
    headers = auth() | {"traceparent": f"00-{trace_id}-b7ad6b7169203331-01"}
    api.get("/orders/1", headers=headers)
    [server] = [s for s in exporter.get_finished_spans() if s.name.startswith("GET")]
    assert format(server.context.trace_id, "032x") == trace_id
