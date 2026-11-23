from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal

from sqlalchemy.orm import Session

from legacy_parity.core.errors import NotRecorded
from legacy_parity.core.models import MONEY, AcctgTrans, AcctgTransEntry
from legacy_parity.core.money import scaled
from legacy_parity.core.reference import Reference
from legacy_parity.core.rules import rule

SERVICES = "accounting/minilang/ledger/GeneralLedgerServices.xml"


@dataclass(frozen=True)
class Entry:
    flag: str
    type_id: str
    amount: Decimal
    product_id: str | None = None


@rule(
    "A1",
    when="a ledger entry needs an account",
    does="A debit on a purchase invoice with a product takes its item type's account, else the uninvoiced receipts "
    "account, whatever its own type maps to. All else takes the default account of its type.",
    source=f"{SERVICES} 466-529",
)
def account(reference: Reference, trans_type: str, entry: Entry) -> str:
    type_id = entry.type_id
    if trans_type == "PURCHASE_INVOICE" and entry.flag == "D":
        if type_id in reference.invoice_item_gl:
            return reference.invoice_item_gl[type_id]
        if entry.product_id:
            type_id = "UNINVOICED_SHIP_RCPT"
    if type_id not in reference.gl_default:
        raise NotRecorded(f"an entry of type {type_id}, which has no account")
    return reference.gl_default[type_id]


@rule(
    "A2",
    when="a ledger entry is stored",
    does="A negative amount becomes positive with the flag flipped, after its account is found. An invoice item type "
    "isn't an account type, so it is stored as null.",
    source=f"{SERVICES} 270-320",
)
def stored(reference: Reference, entry: Entry, gl_account_id: str) -> AcctgTransEntry:
    flag, amount = entry.flag, entry.amount
    if amount < 0:
        flag, amount = ("C" if flag == "D" else "D"), -amount
    return AcctgTransEntry(
        flag=flag,
        gl_account_type_id=None if entry.type_id in reference.invoice_item_gl else entry.type_id,
        gl_account_id=gl_account_id,
        amount=scaled(amount, MONEY),
    )


def post(
    session: Session,
    reference: Reference,
    trans_type: str,
    entries: Sequence[Entry],
    *,
    invoice_id: int | None = None,
    receipt_id: int | None = None,
) -> AcctgTrans:
    rows = []
    for entry in entries:
        # Two roundings: the calculation at ledger scale, then the column.
        entry = Entry(entry.flag, entry.type_id, scaled(entry.amount, reference.ledger_scale), entry.product_id)
        rows.append(stored(reference, entry, account(reference, trans_type, entry)))
    debits, credits = (sum((r.amount for r in rows if r.flag == flag), Decimal(0)) for flag in ("D", "C"))
    if debits != credits:
        raise NotRecorded(f"a {trans_type} transaction with debits of {debits} and credits of {credits}")
    trans = AcctgTrans(type_id=trans_type, is_posted=True, invoice_id=invoice_id, receipt_id=receipt_id)
    session.add(trans)
    session.flush()
    for n, row in enumerate(rows, 1):
        row.trans_id, row.seq = trans.id, f"{n:05d}"
    session.add_all(rows)
    session.flush()
    return trans
