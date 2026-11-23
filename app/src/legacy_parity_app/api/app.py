"""The HTTP API: every action goes through the Guard, one transaction per request."""

from collections.abc import Callable
from decimal import Decimal, InvalidOperation
from typing import Annotated, Any
from uuid import uuid4

from fastapi import FastAPI, Path, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, BeforeValidator, ConfigDict, Field
from sqlalchemy import Engine
from sqlalchemy.orm import Session, sessionmaker

from legacy_parity.core.reference import Reference
from legacy_parity.core.service import OrderLine

from legacy_parity_app.api.auth import Caller, find_caller, require
from legacy_parity_app.api.envelope import envelope, http_status
from legacy_parity_app.api.views import order_view
from legacy_parity_app.safety.errors import Held, Problem
from legacy_parity_app.safety.guard import Guard
from legacy_parity_app.safety.settings import Settings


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


DecimalText = Annotated[Decimal, BeforeValidator(_decimal_text)]
Id = Annotated[int, Path(ge=1, le=2**31 - 1)]


class Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class NewLine(Body):
    product: str
    quantity: DecimalText
    unit_price: DecimalText


class NewOrder(Body):
    lines: list[NewLine] = Field(min_length=1)


class NewReceipt(Body):
    line: str
    quantity: DecimalText
    unit_cost: DecimalText | None = None


def create_app(engine: Engine, reference: Reference, settings: Settings, tokens: dict[str, Caller]) -> FastAPI:
    app = FastAPI(title="LegacyParity purchase-to-pay API")
    sessions = sessionmaker(engine)

    def respond(request: Request, status: int = 200, *, data=None, error: Problem | None = None) -> JSONResponse:
        body = envelope(request.state.request_id, data=data, error=error)
        return JSONResponse(body, status_code=http_status(error) if error else status)

    @app.middleware("http")
    async def identify(request: Request, call_next):
        request.state.request_id = uuid4().hex
        caller = find_caller(tokens, request.headers.get("authorization"))
        if caller is None:
            problem = Problem("UNAUTHORIZED", "a valid bearer token is required")
            response = respond(request, error=problem)
        else:
            request.state.caller = caller
            response = await call_next(request)
        response.headers["X-Request-Id"] = request.state.request_id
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

    def perform(
        request: Request,
        scope: str | None,
        action: Callable[[Guard], Any],
        view: Callable[[Session, Any], dict],
        status: int = 200,
    ) -> JSONResponse:
        caller: Caller = request.state.caller
        if scope is not None:
            require(caller, scope)
        with sessions() as session:
            guard = Guard(session, reference, settings, actor=caller.name)
            try:
                result = action(guard)
                data = view(session, result)
                session.commit()
            except Held as e:
                session.commit()  # the hold is stored; the action never ran
                return respond(request, error=e)
            except Problem:
                session.rollback()
                raise
        return respond(request, status, data=data)

    @app.post("/orders", status_code=201)
    def create_order(request: Request, body: NewOrder):
        lines = [OrderLine(f"{n:05d}", x.product, x.quantity, x.unit_price) for n, x in enumerate(body.lines, 1)]
        return perform(request, "requester", lambda g: g.create_order(lines), order_view, 201)

    @app.get("/orders/{order_id}")
    def get_order(request: Request, order_id: Id):
        return perform(request, None, lambda g: order_id, order_view)

    @app.post("/orders/{order_id}/approve")
    def approve_order(request: Request, order_id: Id):
        return perform(request, "requester", lambda g: g.approve_order(order_id), lambda s, _: order_view(s, order_id))

    @app.post("/orders/{order_id}/shipments", status_code=201)
    def create_shipment(request: Request, order_id: Id):
        view = lambda s, _: order_view(s, order_id)  # noqa: E731
        return perform(request, "receiver", lambda g: g.create_shipment(order_id), view, 201)

    @app.post("/orders/{order_id}/receipts", status_code=201)
    def receive(request: Request, order_id: Id, body: NewReceipt):
        action = lambda g: g.receive(order_id, body.line, body.quantity, body.unit_cost)  # noqa: E731
        return perform(request, "receiver", action, lambda s, _: order_view(s, order_id), 201)

    return app
