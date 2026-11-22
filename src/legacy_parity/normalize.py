"""Turn the recorder's raw events into steps that compare equal when OFBiz did the same thing.

Generated ids become ordinals, amounts lose their scale, and row order stops
mattering. A missing field raises KeyError: a field absent from every pass
must not look like a match.
"""

from decimal import Decimal

ORDER = ("statusId", "grandTotal")
ORDER_ITEM = ("orderItemSeqId", "quantity", "unitPrice", "statusId")
SHIPMENT = ("shipmentId", "shipmentTypeId", "statusId")
SHIPMENT_ITEM = ("shipmentItemSeqId", "quantity")
RECEIPT = ("receiptId", "shipmentId", "orderItemSeqId", "quantityAccepted", "quantityRejected")
INVENTORY = ("inventoryItemId", "quantityOnHandTotal", "unitCost")
INVOICE = ("invoiceId", "invoiceTypeId", "statusId")
INVOICE_ITEM = ("invoiceItemSeqId", "invoiceItemTypeId", "quantity", "amount")
ENTRY = ("debitCreditFlag", "glAccountTypeId", "glAccountId", "amount")

AMOUNTS = {
    "grandTotal", "quantity", "unitPrice", "quantityAccepted", "quantityRejected",
    "quantityOnHandTotal", "unitCost", "amount",
}  # fmt: skip
ID_KINDS = {
    "shipmentId": "shipment",
    "receiptId": "receipt",
    "inventoryItemId": "inventory",
    "invoiceId": "invoice",
}

Ordinals = dict[tuple[str, str], int]


def norm_amount(s: str) -> str:
    """The same text for equal values, whatever their scale: "20.000" and "20.00" give "20"."""
    if not isinstance(s, str):
        raise TypeError(f"amounts must be decimal strings, got {s!r}")
    value = Decimal(s)
    return format(value.normalize(), "f") if value else "0"


def normalize(events: list[dict]) -> list[dict]:
    """Normalize one scenario's events from one pass."""
    ordinals: Ordinals = {}
    return [_event(event, ordinals) for event in events]


def _event(event: dict, ordinals: Ordinals) -> dict:
    state = event["state"]
    _number_new_ids(state, ordinals)
    order = state["order"]
    return {
        "scenario": event["scenario"],
        "index": event["index"],
        "action": event["action"],
        "outcome": event["outcome"],
        "state": {
            "order": None if order is None else _row(order, ORDER, ordinals),
            "items": _rows(state["items"], ORDER_ITEM, ordinals),
            "shipments": _rows(state["shipments"], SHIPMENT, ordinals, SHIPMENT_ITEM),
            "receipts": _rows(state["receipts"], RECEIPT, ordinals),
            "inventory": _rows(state["inventory"], INVENTORY, ordinals),
            "invoices": _rows(state["invoices"], INVOICE, ordinals, INVOICE_ITEM),
        },
        "ledger": sorted((_transaction(t, ordinals) for t in event["ledger"]), key=_transaction_key),
    }


def _number_new_ids(state: dict, ordinals: Ordinals) -> None:
    """Number ids not seen in earlier events, oldest first.

    OFBiz hands out ids in sequence, so id order is creation order. Row order isn't.
    """
    rows = [row for name in ("shipments", "receipts", "inventory", "invoices") for row in state[name]]
    for field, kind in ID_KINDS.items():
        ids = {row[field] for row in rows if row.get(field)}
        seen = sum(k == kind for k, _ in ordinals)
        new = sorted((i for i in ids if (kind, i) not in ordinals), key=lambda i: (len(i), i))
        for n, id_ in enumerate(new, seen + 1):
            ordinals[kind, id_] = n


def _rows(rows: list[dict], fields: tuple[str, ...], ordinals: Ordinals, item_fields: tuple[str, ...] = ()) -> list[dict]:
    """Normalize rows, ordered by their first field: a sequence or a numbered id."""
    key = fields[0]
    by_ordinal = key in ID_KINDS
    ordered = sorted(rows, key=lambda row: ordinals[ID_KINDS[key], row[key]] if by_ordinal else row[key])
    return [
        _row(row, fields, ordinals) | ({"items": _rows(row["items"], item_fields, ordinals)} if item_fields else {})
        for row in ordered
    ]


def _row(row: dict, fields: tuple[str, ...], ordinals: Ordinals) -> dict:
    return {field: _value(field, row[field], ordinals) for field in fields}


def _value(field: str, value: str | None, ordinals: Ordinals) -> str | None:
    if value is None:
        return None
    if field in ID_KINDS:
        kind = ID_KINDS[field]
        return f"{kind}#{ordinals[kind, value]}"
    return norm_amount(value) if field in AMOUNTS else value


def _transaction(raw: dict, ordinals: Ordinals) -> dict:
    return {
        "acctgTransTypeId": raw["acctgTransTypeId"],
        "isPosted": raw["isPosted"],
        "entries": sorted((_row(e, ENTRY, ordinals) for e in raw["entries"]), key=_entry_key),
    }


def _entry_key(entry: dict) -> tuple[str, ...]:
    return tuple(entry[f] or "" for f in ("debitCreditFlag", "glAccountId", "glAccountTypeId", "amount"))


def _transaction_key(transaction: dict) -> tuple:
    entries = [_entry_key(e) for e in transaction["entries"]]
    return transaction["acctgTransTypeId"], entries, transaction["isPosted"] or ""
