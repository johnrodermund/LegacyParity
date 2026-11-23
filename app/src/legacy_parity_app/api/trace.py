"""The request log behind `GET /orders/{id}/trace`, and which ledger transactions a request added."""

from sqlalchemy import or_, select
from sqlalchemy.orm import Session, sessionmaker

from legacy_parity.core.models import AcctgTrans, Invoice, ShipmentReceipt

from legacy_parity_app.safety.models import Hold, RequestLog


def ledger_ids(session: Session, order_id: int, after: int) -> list[int]:
    """Transactions of this order added after `after`: another order's, committed meanwhile, aren't this request's."""
    receipts = select(ShipmentReceipt.id).where(ShipmentReceipt.order_id == order_id)
    invoices = select(Invoice.id).where(Invoice.order_id == order_id)
    query = (
        select(AcctgTrans.id)
        .where(AcctgTrans.id > after, or_(AcctgTrans.receipt_id.in_(receipts), AcctgTrans.invoice_id.in_(invoices)))
        .order_by(AcctgTrans.id)
    )
    return list(session.scalars(query))


def _id(text: str) -> int | None:
    """A path id the database can hold, or None: the router refused anything else with 422."""
    return int(text) if text.isdigit() and 1 <= int(text) <= 2**31 - 1 else None


def order_of(session: Session, path_params: dict) -> int | None:
    """The order a request was about, from its path, even when the request was refused."""
    if "order_id" in path_params:
        return _id(path_params["order_id"])
    if (invoice_id := _id(path_params.get("invoice_id", ""))) is not None:
        return session.scalar(select(Invoice.order_id).where(Invoice.id == invoice_id))
    if (hold_id := _id(path_params.get("hold_id", ""))) is not None:
        return session.scalar(select(Hold.order_id).where(Hold.id == hold_id))
    return None


def log_request(
    sessions: sessionmaker,
    *,
    request_id: str,
    actor: str | None,
    method: str,
    path: str,
    path_params: dict,
    order_id: int | None,
    status_code: int,
    error_code: str | None,
    ledger: list[int],
) -> None:
    with sessions.begin() as session:
        if order_id is None:
            order_id = order_of(session, path_params)
        session.add(
            RequestLog(
                request_id=request_id,
                actor=actor,
                method=method,
                path=path,
                order_id=order_id,
                status_code=status_code,
                error_code=error_code,
                ledger=ledger,
            )
        )


def trace_entries(session: Session, order_id: int) -> list[dict]:
    rows = session.scalars(
        select(RequestLog).where(RequestLog.order_id == order_id).order_by(RequestLog.id)
    )
    return [
        {
            "request_id": r.request_id,
            "at": r.created_at.isoformat(),
            "actor": r.actor,
            "method": r.method,
            "path": r.path,
            "status": r.status_code,
            "error_code": r.error_code,
            "ledger": r.ledger,
        }
        for r in rows
    ]
