"""The agent's tools: one per API call its token may make, plus two that end the run.

Every tool is strict. Strict schemas take no string or number constraints, so money is typed as a string and
described as a decimal; the API's 422 checks the rest and goes back to the model as an error it can fix.
A nullable field is `anyOf` string or null, and a null is left out of the request body.
"""

import json
from dataclasses import dataclass
from html import escape

import httpx
from opentelemetry import propagate, trace
from opentelemetry.trace import SpanKind, Tracer

DECIMAL = 'decimal as a string, e.g. "20.00"'
ENDING = {"ask_person", "finish"}
ISSUE_KINDS = ["over_delivery", "price_mismatch", "price_change", "approval_pending", "ambiguous_product", "refused", "other"]


def _string(description: str) -> dict:
    return {"type": "string", "description": description}


def _nullable(description: str) -> dict:
    return {"anyOf": [{"type": "string"}, {"type": "null"}], "description": description}


def _id(what: str) -> dict:
    return {"type": "integer", "description": f"the {what} id"}


def _object(**properties: dict) -> dict:
    return {"type": "object", "properties": properties, "required": list(properties), "additionalProperties": False}


def _tool(name: str, description: str, **properties: dict) -> dict:
    return {"name": name, "description": description, "strict": True, "input_schema": _object(**properties)}


TOOLS = [
    _tool("get_order", "Read an order: status, lines with quantities received, shipment and invoices.", order_id=_id("order")),
    _tool(
        "create_order",
        "Create a purchase order.",
        lines={
            "type": "array",
            "items": _object(product=_string("product id"), quantity=_string(DECIMAL), unit_price=_string(DECIMAL)),
        },
    ),
    _tool("approve_order", "Approve a created order. Large orders are held for an approver.", order_id=_id("order")),
    _tool("create_shipment", "Open the incoming shipment for an approved order, before receiving.", order_id=_id("order")),
    _tool(
        "receive",
        "Record goods received on an order line. unit_cost is null to use the order price.",
        order_id=_id("order"),
        line=_string('order line, e.g. "00001"'),
        quantity=_string(DECIMAL),
        unit_cost=_nullable(DECIMAL + ", or null for the order price"),
    ),
    _tool(
        "record_vendor_invoice",
        "Record the invoice the vendor sent, exactly as the vendor wrote it.",
        order_id=_id("order"),
        vendor_reference=_string("the vendor's invoice number"),
        note=_nullable("the vendor's note, or null"),
        lines={
            "type": "array",
            "items": _object(line=_string('order line, e.g. "00001"'), quantity=_string(DECIMAL), unit_price=_string(DECIMAL)),
        },
    ),
    _tool("get_invoice", "Read an invoice: status, items and match result.", invoice_id=_id("invoice")),
    _tool("match_invoice", "Compare the vendor's invoice with the order, the receipts and this invoice.", invoice_id=_id("invoice")),
    _tool(
        "edit_invoice_item",
        "Change an invoice item's amount (unit price).",
        invoice_id=_id("invoice"),
        seq=_string('invoice item, e.g. "00001"'),
        amount=_string(DECIMAL),
    ),
    _tool("mark_invoice_ready", "Mark an invoice ready for payment. This posts it to the ledger.", invoice_id=_id("invoice")),
    _tool("get_trace", "List every API request made about an order, with its ledger entries.", order_id=_id("order")),
    _tool("ask_person", "Stop and ask a person a question instead of guessing. Ends the run.", question=_string("the question")),
    _tool(
        "finish",
        "End the run with what happened and anything a person must decide.",
        outcome={"type": "string", "enum": ["completed", "stopped"], "description": "completed: the task is done"},
        summary=_string("what you did, in a few sentences"),
        issues={
            "type": "array",
            "items": _object(kind={"type": "string", "enum": ISSUE_KINDS}, detail=_string("what a person must know")),
        },
    ),
]

# name -> (method, path template, the arguments that go in the path)
ROUTES = {
    "get_order": ("GET", "/orders/{order_id}", ["order_id"]),
    "create_order": ("POST", "/orders", []),
    "approve_order": ("POST", "/orders/{order_id}/approve", ["order_id"]),
    "create_shipment": ("POST", "/orders/{order_id}/shipments", ["order_id"]),
    "receive": ("POST", "/orders/{order_id}/receipts", ["order_id"]),
    "record_vendor_invoice": ("POST", "/orders/{order_id}/vendor-invoices", ["order_id"]),
    "get_invoice": ("GET", "/invoices/{invoice_id}", ["invoice_id"]),
    "match_invoice": ("POST", "/invoices/{invoice_id}/match", ["invoice_id"]),
    "edit_invoice_item": ("PATCH", "/invoices/{invoice_id}/items/{seq}", ["invoice_id", "seq"]),
    "mark_invoice_ready": ("POST", "/invoices/{invoice_id}/ready", ["invoice_id"]),
    "get_trace": ("GET", "/orders/{order_id}/trace", ["order_id"]),
}


@dataclass(frozen=True)
class ToolOutcome:
    content: str
    is_error: bool
    status: int | None
    error_code: str | None


def _without_nulls(value):
    if isinstance(value, dict):
        return {k: _without_nulls(v) for k, v in value.items() if v is not None}
    if isinstance(value, list):
        return [_without_nulls(v) for v in value]
    return value


class Api:
    def __init__(self, http: httpx.Client, token: str, tracer: Tracer | None = None):
        self.http = http
        self.token = token
        self.tracer = tracer or trace.get_tracer("legacy_parity_app.agent")

    def call(self, name: str, args: dict, key: str) -> ToolOutcome:
        method, template, in_path = ROUTES[name]
        path = template.format(**{k: args[k] for k in in_path})
        body = _without_nulls({k: v for k, v in args.items() if k not in in_path})
        with self.tracer.start_as_current_span(f"tool.{name}", kind=SpanKind.CLIENT):
            headers = {"Authorization": f"Bearer {self.token}"}
            if method != "GET":
                headers["Idempotency-Key"] = key
            propagate.inject(headers)
            try:
                response = self.http.request(method, path, json=body if method != "GET" else None, headers=headers)
            except httpx.HTTPError as e:
                error = {"code": "API_UNREACHABLE", "message": f"the API could not be reached: {e}", "retryable": True}
                return ToolOutcome(json.dumps({"ok": False, "error": error}), True, None, "API_UNREACHABLE")
        try:
            envelope = response.json()
        except ValueError:
            envelope = None
        if not isinstance(envelope, dict):
            error = {"code": "INTERNAL", "message": f"the API answered {response.status_code} without JSON", "retryable": True}
            return ToolOutcome(json.dumps({"ok": False, "error": error}), True, response.status_code, "INTERNAL")
        ok = bool(envelope.get("ok"))
        code = None if ok else (envelope.get("error") or {}).get("code")
        held = response.status_code == 202  # waiting for an approver: not something the agent got wrong
        return ToolOutcome(json.dumps(envelope), not ok and not held, response.status_code, code)


def wrap_vendor(kind: str, text: str) -> str:
    """Vendor text as data. Escaping < and > means the text can't close its wrapper or open another."""
    return f'<vendor_document kind="{escape(kind)}">\n{escape(text, quote=False)}\n</vendor_document>'
