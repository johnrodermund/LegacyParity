"""The HTTP API: every action goes through the Guard, one transaction per request."""

from collections.abc import Callable
from decimal import Decimal, InvalidOperation
from typing import Annotated, Any
from uuid import uuid4

from fastapi import FastAPI, Path, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from opentelemetry import propagate, trace
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.trace import SpanKind
from pydantic import AfterValidator, BaseModel, BeforeValidator, ConfigDict, Field
from sqlalchemy import Engine
from sqlalchemy.orm import Session, sessionmaker

from legacy_parity.core.models import INVOICE_AMOUNT, QUANTITY, UNIT_COST, UNIT_PRICE, OrderHeader
from legacy_parity.core.money import fits
from legacy_parity.core.reference import Reference
from legacy_parity.core.service import OrderLine

from legacy_parity_app.api.allowed import allowed_actions
from legacy_parity_app.api.auth import Caller, find_caller, require
from legacy_parity_app.api.dryrun import kept, ledger_of, track_ledger
from legacy_parity_app.api.idempotency import claim, release_claim, request_hash, store
from legacy_parity_app.api.trace import log_request, order_of, trace_entries
from legacy_parity_app.api.envelope import envelope, http_status
from legacy_parity_app.api.views import hold_view, invoice_view, order_view
from legacy_parity_app.safety.errors import Blocked, Held, Problem
from legacy_parity_app.safety.guard import Guard
from legacy_parity_app.safety.holds import pending_holds, reject, release
from legacy_parity_app.safety.matching import MatchResult, VendorLine
from legacy_parity_app.safety.models import Hold
from legacy_parity_app.safety.repeats import check_repeat, clear_refusals, log_refusal, request_fingerprint
from legacy_parity_app.safety.rules import BY_ID
from legacy_parity_app.safety.settings import Settings

ADVISORY = "match failed; safety is off, so it is advisory"
NOT_COUNTED = ("IDEMPOTENCY_KEY_REUSED", "REPEATED_REFUSAL")  # not refusals of the request itself


def _decimal_text(value: Any) -> Decimal:
    """Money and quantities travel as strings, so nothing is rounded on the way in."""
    if not isinstance(value, str):
        raise ValueError('must be a string such as "20.00", not a JSON number')
    try:
        number = Decimal(value)
    except InvalidOperation:
        raise ValueError("isn't a decimal number") from None
    if not number.is_finite():
        raise ValueError("must be a finite number")
    return number


def _at_scale(scale: int) -> Callable[[Decimal], Decimal]:
    """Refuse what the core would round or can't store, instead of letting it round."""

    def check(number: Decimal) -> Decimal:
        if not fits(number, scale) or number != number.quantize(Decimal(1).scaleb(-scale)):
            raise ValueError(f"may have at most {scale} decimals and {18 - scale} digits before the point")
        return number

    return check


def _decimal(scale: int):
    return Annotated[Decimal, BeforeValidator(_decimal_text), AfterValidator(_at_scale(scale))]


Quantity = _decimal(QUANTITY)
UnitPrice = _decimal(UNIT_PRICE)
UnitCost = _decimal(UNIT_COST)
Amount = _decimal(INVOICE_AMOUNT)
Id = Annotated[int, Path(ge=1, le=2**31 - 1)]
Seq = Annotated[str, Path(pattern=r"^\d{5}$")]


class Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class NewLine(Body):
    product: str
    quantity: Quantity
    unit_price: UnitPrice


class NewOrder(Body):
    lines: list[NewLine] = Field(min_length=1)


class NewReceipt(Body):
    line: str
    quantity: Quantity
    unit_cost: UnitCost | None = None


class NewVendorLine(Body):
    line: str
    quantity: Quantity
    unit_price: UnitPrice


class NewVendorInvoice(Body):
    vendor_reference: str = Field(min_length=1, max_length=200)
    note: str | None = Field(default=None, max_length=4000)
    lines: list[NewVendorLine]


class ItemEdit(Body):
    amount: Amount


# What perform returns from a view: the data, and the order whose next actions to offer (None: no order).
View = Callable[[Session, Any], tuple[dict, int | None]]


def create_app(
    engine: Engine,
    reference: Reference,
    settings: Settings,
    tokens: dict[str, Caller],
    tracer_provider: TracerProvider | None = None,
) -> FastAPI:
    app = FastAPI(title="LegacyParity purchase-to-pay API")
    sessions = sessionmaker(engine)
    tracer = (tracer_provider or trace.get_tracer_provider()).get_tracer("legacy_parity_app")

    def send(request: Request, body: dict, status: int, headers: dict | None = None) -> JSONResponse:
        """Every response leaves through here, so the request log knows its error code."""
        request.state.error_code = body["error"]["code"] if body.get("error") else None
        return JSONResponse(body, status, headers=headers)

    def respond(request: Request, status: int = 200, *, data=None, error=None, warnings=(), allowed=()) -> JSONResponse:
        body = envelope(request.state.request_id, data=data, error=error, warnings=warnings, allowed=allowed)
        return send(request, body, http_status(error) if error else status)

    @app.middleware("http")
    async def identify(request: Request, call_next):
        """Request id, caller, a server span (child of an incoming traceparent), and the request log."""
        request.state.request_id = uuid4().hex
        request.state.ledger = []
        caller = find_caller(tokens, request.headers.get("authorization"))
        parent = propagate.extract(dict(request.headers))
        with tracer.start_as_current_span(request.method, context=parent, kind=SpanKind.SERVER) as span:
            span.set_attribute("parity.request_id", request.state.request_id)
            if caller is None:
                response = respond(request, error=Problem("UNAUTHORIZED", "a valid bearer token is required"))
            else:
                request.state.caller = caller
                try:
                    response = await call_next(request)
                except Exception:
                    response = respond(request, error=Problem("INTERNAL", "something failed on the server"))
            route = request.scope.get("route")
            span.update_name(f"{request.method} {route.path if route else request.url.path}")
            span.set_attribute("http.response.status_code", response.status_code)
        response.headers["X-Request-Id"] = request.state.request_id
        if not getattr(request.state, "dry_run", False):
            await run_in_threadpool(
                log_request,
                sessions,
                request_id=request.state.request_id,
                actor=caller.name if caller else None,
                method=request.method,
                path=request.url.path,
                path_params=dict(request.scope.get("path_params") or {}),
                order_id=getattr(request.state, "order_id", None),
                status_code=response.status_code,
                error_code=getattr(request.state, "error_code", None),
                ledger=request.state.ledger,
            )
        return response

    @app.exception_handler(Problem)
    async def problem(request: Request, e: Problem):
        return respond(request, error=e)

    @app.exception_handler(RequestValidationError)
    async def invalid(request: Request, e: RequestValidationError):
        details = {"errors": [{"field": ".".join(map(str, x["loc"])), "problem": x["msg"]} for x in e.errors()]}
        return respond(request, error=Problem("INVALID_REQUEST", "the request doesn't fit the schema", details=details))

    @app.exception_handler(Exception)
    async def failed(request: Request, e: Exception):
        return respond(request, error=Problem("INTERNAL", "something failed on the server"))

    def run_read(request: Request, view: View) -> JSONResponse:
        caller: Caller = request.state.caller
        with sessions() as session:
            data, order_id = view(session, None)
            allowed = [] if order_id is None else allowed_actions(session, reference, settings, caller, order_id)
        return respond(request, data=data, allowed=allowed)

    def perform(
        request: Request,
        scope: str | None,
        action: Callable[[Guard], Any],
        view: View,
        status: int = 200,
        check: Callable[[Any], tuple[Problem | None, list[str]]] = lambda result: (None, []),
        body: BaseModel | None = None,
    ) -> JSONResponse:
        """Run the action and its view in one transaction, under the caller's idempotency key.

        A hold, or a problem `check` finds, still commits. A refusal rolls back, then is logged for S7."""
        caller: Caller = request.state.caller
        if scope is not None:
            require(caller, scope)
        payload = {} if body is None else body.model_dump(mode="json")
        if dry_run(request):
            return rehearse(request, caller, action, view, check)
        key = request.headers.get("idempotency-key")
        if not key:
            raise Problem(
                "IDEMPOTENCY_KEY_REQUIRED",
                "send an Idempotency-Key header, unique per intended action",
                next_steps=["retry with a new Idempotency-Key"],
            )
        path = request.url.path
        fingerprint = request_fingerprint(caller.name, request.method, path, payload)
        with sessions() as session:
            guard = Guard(session, reference, settings, actor=caller.name)
            try:
                stored = claim(session, caller.name, key, request_hash(request.method, path, payload))
                if stored is not None:
                    session.rollback()
                    return send(request, stored.body, stored.status_code, headers={"Idempotent-Replay": "true"})
                check_repeat(session, settings, caller.name, fingerprint)
                flushed = track_ledger(session)
                with tracer.start_as_current_span(f"guard.{request.scope['endpoint'].__name__}") as span:
                    span.set_attribute("parity.request_id", request.state.request_id)
                    result = action(guard)
                    found, warnings = check(result)
                    data, order_id = view(session, result)
                    request.state.ledger = kept(session, flushed)
                    request.state.order_id = order_id
                    span.set_attribute("parity.ledger_trans_ids", request.state.ledger)
                allowed = [] if order_id is None else allowed_actions(session, reference, settings, caller, order_id)
            except Held as e:
                held = envelope(request.state.request_id, error=e)
                store(session, caller.name, key, 202, held)
                session.commit()  # the hold is stored; the action never ran
                return send(request, held, 202)
            except Problem as e:
                session.rollback()
                if e.code not in NOT_COUNTED:
                    refused(request, caller, fingerprint, e.code)
                raise
            if found is not None:
                release_claim(session, caller.name, key)
                session.commit()
                refused(request, caller, fingerprint, found.code)
                return respond(request, error=found)
            if order_id is not None:
                clear_refusals(session, order_id)
            done = envelope(request.state.request_id, data=data, warnings=warnings, allowed=allowed)
            store(session, caller.name, key, status, done)
            session.commit()
        return send(request, done, status)

    def refused(request: Request, caller: Caller, fingerprint: str, code: str) -> None:
        """Logged for S7, against the order the request was about, so a change to that order clears it."""
        with sessions() as session:
            order_id = order_of(session, dict(request.path_params))
        log_refusal(sessions, caller.name, fingerprint, code, order_id)

    def rehearse(request: Request, caller: Caller, action, view: View, check) -> JSONResponse:
        """The whole action, then a rollback: no row, hold, key, refusal or log entry is kept."""
        request.state.dry_run = True
        marker = {"dry_run": True}
        with sessions() as session:
            guard = Guard(session, reference, settings, actor=caller.name)
            try:
                flushed = track_ledger(session)
                result = action(guard)
                found, warnings = check(result)
                _, order_id = view(session, result)
                effects = marker | {
                    "order": None if order_id is None else order_view(session, order_id),
                    "ledger": ledger_of(session, kept(session, flushed)),
                }
            except Held as e:
                would = Held(
                    e.code,
                    e.message,
                    details={k: v for k, v in e.details.items() if k != "hold_id"},
                    next_steps=["a real request would be held for a person to release or reject"],
                )
                return respond(request, data=marker, error=would)
            except Problem as e:
                return respond(request, data=marker, error=e)
            finally:
                session.rollback()
        if found is not None:
            return respond(request, data=marker, error=found)
        return respond(request, data=effects, warnings=warnings)

    def dry_run(request: Request) -> bool:
        value = request.query_params.get("dry_run")
        if value not in (None, "true", "false"):
            raise Problem("INVALID_REQUEST", "dry_run must be true or false", details={"errors": [{"field": "dry_run"}]})
        return value == "true"

    def order(order_id: int) -> View:
        return lambda session, _: (order_view(session, order_id), order_id)

    def invoice(invoice_id: int) -> View:
        def view(session: Session, _) -> tuple[dict, int]:
            data = invoice_view(session, invoice_id)
            return data, data["order_id"]

        return view

    def hold(hold_id: int) -> View:
        def view(session: Session, _) -> tuple[dict, int]:
            found = session.get(Hold, hold_id)
            if found is None:
                raise Problem("NOT_FOUND", f"hold {hold_id}")
            return hold_view(found), found.order_id

        return view

    # Orders

    @app.post("/orders", status_code=201)
    def create_order(request: Request, body: NewOrder):
        lines = [OrderLine(f"{n:05d}", x.product, x.quantity, x.unit_price) for n, x in enumerate(body.lines, 1)]
        return perform(request, "requester", lambda g: g.create_order(lines), lambda s, o: order(o)(s, o), 201, body=body)

    @app.get("/orders/{order_id}")
    def get_order(request: Request, order_id: Id):
        return run_read(request, order(order_id))

    @app.get("/orders/{order_id}/trace")
    def get_trace(request: Request, order_id: Id):
        def view(session: Session, _) -> tuple[dict, None]:
            if session.get(OrderHeader, order_id) is None:
                raise Problem("NOT_FOUND", f"order {order_id}")
            return {"order_id": order_id, "requests": trace_entries(session, order_id)}, None

        return run_read(request, view)

    @app.post("/orders/{order_id}/approve")
    def approve_order(request: Request, order_id: Id):
        return perform(request, "requester", lambda g: g.approve_order(order_id), order(order_id))

    @app.post("/orders/{order_id}/shipments", status_code=201)
    def create_shipment(request: Request, order_id: Id):
        return perform(request, "receiver", lambda g: g.create_shipment(order_id), order(order_id), 201)

    @app.post("/orders/{order_id}/receipts", status_code=201)
    def receive(request: Request, order_id: Id, body: NewReceipt):
        action = lambda g: g.receive(order_id, body.line, body.quantity, body.unit_cost)  # noqa: E731
        return perform(request, "receiver", action, order(order_id), 201, body=body)

    @app.post("/orders/{order_id}/vendor-invoices", status_code=201)
    def record_vendor_invoice(request: Request, order_id: Id, body: NewVendorInvoice):
        lines = [VendorLine(x.line, x.quantity, x.unit_price) for x in body.lines]
        action = lambda g: g.record_vendor_invoice(order_id, body.vendor_reference, lines, body.note)  # noqa: E731
        return perform(
            request,
            "requester",
            action,
            lambda s, v: ({"vendor_invoice_id": v, "order_id": order_id}, order_id),
            201,
            body=body,
        )

    # Invoices

    @app.get("/invoices/{invoice_id}")
    def get_invoice(request: Request, invoice_id: Id):
        return run_read(request, invoice(invoice_id))

    @app.post("/invoices/{invoice_id}/match")
    def match_invoice(request: Request, invoice_id: Id):
        def check(result: MatchResult) -> tuple[Problem | None, list[str]]:
            if result.passed:
                return None, []
            if not settings.safety:
                return None, [ADVISORY]
            rule = BY_ID["S3"]
            problem = Blocked(
                rule.code,
                "the vendor invoice doesn't match the order, the receipts and the invoice",
                details={"lines": result.lines},
                next_steps=["report the mismatch to a person", "don't mark the invoice ready"],
            )
            return problem, []

        return perform(request, "requester", lambda g: g.match(invoice_id), invoice(invoice_id), check=check)

    @app.patch("/invoices/{invoice_id}/items/{seq}")
    def edit_invoice_item(request: Request, invoice_id: Id, seq: Seq, body: ItemEdit):
        action = lambda g: g.edit_invoice_item(invoice_id, seq, body.amount)  # noqa: E731
        return perform(request, "requester", action, invoice(invoice_id), body=body)

    @app.post("/invoices/{invoice_id}/ready")
    def mark_invoice_ready(request: Request, invoice_id: Id):
        action = lambda g: g.set_invoice_status(invoice_id, "INVOICE_READY")  # noqa: E731
        return perform(request, "requester", action, invoice(invoice_id))

    # Holds

    @app.get("/holds")
    def list_holds(request: Request):
        require(request.state.caller, "approver")
        return run_read(request, lambda s, _: ({"holds": [hold_view(h) for h in pending_holds(s)]}, None))

    @app.post("/holds/{hold_id}/release")
    def release_hold(request: Request, hold_id: Id):
        approver = request.state.caller.name
        action = lambda g: release(g.session, reference, settings, hold_id, approver)  # noqa: E731
        return perform(request, "approver", action, hold(hold_id))

    @app.post("/holds/{hold_id}/reject")
    def reject_hold(request: Request, hold_id: Id):
        approver = request.state.caller.name
        return perform(request, "approver", lambda g: reject(g.session, hold_id, approver), hold(hold_id))

    return app
