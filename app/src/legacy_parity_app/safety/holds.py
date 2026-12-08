"""Holds: actions a rule stored for a person. Only an approver releases or rejects them."""

from decimal import Decimal
from typing import TYPE_CHECKING, NoReturn

from sqlalchemy import select
from sqlalchemy.orm import Session

from legacy_parity.core.reference import Reference

from legacy_parity_app.safety.errors import Held, Problem, num
from legacy_parity_app.safety.models import Hold
from legacy_parity_app.safety.rules import BY_ID
from legacy_parity_app.safety.settings import Settings

if TYPE_CHECKING:
    from legacy_parity_app.safety.guard import Guard

DECIMALS = ("quantity", "unit_cost", "amount")  # arguments stored as text, given back as Decimal


def hold(guard: "Guard", rule_id: str, order_id: int, action: str, args: dict, message: str, details: dict) -> NoReturn:
    """Store the action, or find the same one already pending, and raise `Held`. Nothing else happens."""
    rule = BY_ID[rule_id]
    stored = {k: num(v) if isinstance(v, Decimal) else v for k, v in args.items()}
    found = next((h for h in pending_holds(guard.session, order_id) if (h.action, h.args) == (action, stored)), None)
    if found is None:
        found = Hold(
            order_id=order_id, rule_id=rule.id, code=rule.code, action=action, args=stored, requested_by=guard.actor
        )
        guard.session.add(found)
        guard.session.flush()
    raise Held(
        rule.code,
        message,
        details=details | {"hold_id": found.id},
        next_steps=[f"wait for a person to release or reject hold {found.id}", "tell the person why it is needed"],
    )


def pending_holds(session: Session, order_id: int | None = None) -> list[Hold]:
    query = select(Hold).where(Hold.status == "pending").order_by(Hold.id)
    if order_id is not None:
        query = query.where(Hold.order_id == order_id)
    return list(session.scalars(query))


def release(session: Session, reference: Reference, settings: Settings, hold_id: int, approver: str) -> dict:
    """Run the held action again, skipping only the rule that held it. If it fails, the hold stays pending."""
    from legacy_parity_app.safety.guard import Guard

    found = _locked_pending(session, hold_id)
    args = {k: Decimal(v) if k in DECIMALS and v is not None else v for k, v in found.args.items()}
    guard = Guard(session, reference, settings, actor=found.requested_by)
    returned = getattr(guard, found.action)(**args, skip=frozenset({found.rule_id}))
    found.status, found.decided_by, found.result = "released", approver, {"id": returned}
    session.flush()
    return found.result


def reject(session: Session, hold_id: int, approver: str) -> None:
    found = _locked_pending(session, hold_id)
    found.status, found.decided_by = "rejected", approver
    session.flush()


def _locked_pending(session: Session, hold_id: int) -> Hold:
    """Locked until the transaction ends, so two approvers can't both decide it."""
    query = select(Hold).where(Hold.id == hold_id).with_for_update().execution_options(populate_existing=True)
    found = session.scalars(query).first()
    if found is None:
        raise Problem("NOT_FOUND", f"hold {hold_id}")
    if found.status != "pending":
        raise Problem("HOLD_NOT_PENDING", f"hold {hold_id} is {found.status}")
    return found
