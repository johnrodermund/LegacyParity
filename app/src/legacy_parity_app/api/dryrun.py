"""Dry runs: the whole action in a transaction that is rolled back, reporting what it would have done."""

from sqlalchemy import event, select
from sqlalchemy.orm import Session

from legacy_parity.core.models import AcctgTrans, AcctgTransEntry


def track_ledger(session: Session) -> list[int]:
    """Ids of the ledger transactions this session flushes from now on, filled in as it flushes."""
    ids: list[int] = []

    @event.listens_for(session, "after_flush")
    def collect(flushed: Session, _context) -> None:
        ids.extend(o.id for o in flushed.new if isinstance(o, AcctgTrans))

    return ids


def kept(session: Session, ids: list[int]) -> list[int]:
    """Those still there: a savepoint rolled back, such as a rehearsal before a hold, takes its own away."""
    return list(session.scalars(select(AcctgTrans.id).where(AcctgTrans.id.in_(ids)).order_by(AcctgTrans.id)))


def ledger_of(session: Session, ids: list[int]) -> list[dict]:
    """These ledger transactions, with their entries."""
    transactions = session.scalars(select(AcctgTrans).where(AcctgTrans.id.in_(ids)).order_by(AcctgTrans.id))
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
