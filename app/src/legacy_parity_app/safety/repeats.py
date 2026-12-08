"""S7: the same refused request a third time is refused before it runs.

Refusals count only while the order stays as it was: once any action on the order succeeds, its refusals are
cleared, so a request that failed for a reason since put right can run."""

import hashlib
import json

from sqlalchemy import delete, select
from sqlalchemy.orm import Session, sessionmaker

from legacy_parity_app.safety.errors import Blocked
from legacy_parity_app.safety.models import Refusal
from legacy_parity_app.safety.rules import BY_ID
from legacy_parity_app.safety.settings import Settings

LIMIT = 2  # earlier refusals of the same request


def request_fingerprint(actor: str, method: str, path: str, body: dict) -> str:
    request = {k: v for k, v in body.items() if k != "dry_run"}
    content = json.dumps([actor, method, path, request], sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(content.encode()).hexdigest()


def check_repeat(session: Session, settings: Settings, actor: str, fingerprint: str) -> None:
    if not settings.safety:
        return
    query = select(Refusal.code).where(Refusal.actor == actor, Refusal.fingerprint == fingerprint).order_by(Refusal.id)
    codes = list(session.scalars(query))
    if len(codes) >= LIMIT:
        raise Blocked(
            BY_ID["S7"].code,
            f"this request was refused {len(codes)} times before",
            details={"previous_codes": codes},
            next_steps=["change the request, or ask a person"],
        )


def log_refusal(
    sessions: sessionmaker, actor: str, fingerprint: str, code: str, order_id: int | None = None
) -> None:
    """In a transaction of its own: the refused action's transaction is rolled back."""
    with sessions.begin() as session:
        session.add(Refusal(actor=actor, fingerprint=fingerprint, code=code, order_id=order_id))


def clear_refusals(session: Session, order_id: int) -> None:
    """The order changed: earlier refusals of requests about it no longer say they would fail again."""
    session.execute(delete(Refusal).where(Refusal.order_id == order_id))
