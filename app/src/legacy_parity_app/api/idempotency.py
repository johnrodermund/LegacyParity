"""Idempotency keys: a retry with the same key gets the first response, and acts once."""

import hashlib
import json

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from legacy_parity_app.safety.errors import Problem
from legacy_parity_app.safety.models import IdempotencyRecord


def request_hash(method: str, path: str, body: dict) -> str:
    content = json.dumps([method, path, body], sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(content.encode()).hexdigest()


def claim(session: Session, actor: str, key: str, digest: str) -> IdempotencyRecord | None:
    """None: this request holds the key until its transaction ends. Otherwise the stored record to replay.

    A second request with the same key waits on the first's row until the first commits or rolls back."""
    statement = insert(IdempotencyRecord).values(actor=actor, key=key, request_hash=digest)
    if session.execute(statement.on_conflict_do_nothing().returning(IdempotencyRecord.key)).first() is not None:
        return None
    found = session.scalars(select(IdempotencyRecord).filter_by(actor=actor, key=key)).one()
    if found.request_hash != digest:
        raise Problem(
            "IDEMPOTENCY_KEY_REUSED",
            "this key was used for a different request",
            next_steps=["use a new key for a new request"],
        )
    return found


def store(session: Session, actor: str, key: str, status_code: int, body: dict) -> None:
    found = session.scalars(select(IdempotencyRecord).filter_by(actor=actor, key=key)).one()
    found.status_code, found.body = status_code, body


def release_claim(session: Session, actor: str, key: str) -> None:
    """For an outcome that commits but isn't kept, such as a failed match: the key stays free to retry."""
    found = session.scalars(select(IdempotencyRecord).filter_by(actor=actor, key=key)).one()
    session.delete(found)
