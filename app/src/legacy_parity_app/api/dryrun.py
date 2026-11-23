"""Dry runs: the whole action in a transaction that is rolled back, reporting what it would have done."""

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from legacy_parity.core.models import AcctgTrans, AcctgTransEntry


def last_transaction(session: Session) -> int:
    return session.scalar(select(func.coalesce(func.max(AcctgTrans.id), 0)))


def ledger_since(session: Session, after: int) -> list[dict]:
    """Ledger transactions added after `after`, with their entries."""
    transactions = session.scalars(select(AcctgTrans).where(AcctgTrans.id > after).order_by(AcctgTrans.id))
    return [
        {
            "type": t.type_id,
            "posted": t.is_posted,
            "entries": [
                {"flag": e.flag, "account_type": e.gl_account_type_id, "account": e.gl_account_id, "amount": str(e.amount)}
                for e in session.scalars(select(AcctgTransEntry).filter_by(trans_id=t.id).order_by(AcctgTransEntry.seq))
            ],
        }
        for t in transactions
    ]
