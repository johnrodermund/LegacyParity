"""OFBiz's settings and status rules, as data captured from a running OFBiz."""

import json
from dataclasses import dataclass
from pathlib import Path

HALF_UP = {"HalfUp", "ROUND_HALF_UP"}


@dataclass(frozen=True)
class Reference:
    status_changes: frozenset[tuple[str, str]]
    gl_default: dict[str, str]
    invoice_item_gl: dict[str, str]
    order_scale: int
    invoice_scale: int
    invoice_qty_scale: int
    ledger_scale: int

    def allows(self, old: str, new: str) -> bool:
        return (old, new) in self.status_changes


def load_reference(path: Path) -> Reference:
    data = json.loads(path.read_text(encoding="utf-8"))
    arithmetic = _get(data, "arithmetic")
    for name in ("order.rounding", "invoice.rounding", "ledger.rounding"):
        if _get(arithmetic, name) not in HALF_UP:
            raise ValueError(f"{name} is {arithmetic[name]!r}: only half up is supported")
    invoice_item_gl = {r["invoiceItemTypeId"]: r["defaultGlAccountId"] for r in _get(data, "invoiceItemType")}
    invoice_item_gl |= {r["invoiceItemTypeId"]: r["glAccountId"] for r in _get(data, "invoiceItemTypeGlAccount")}
    return Reference(
        status_changes=frozenset((r["statusId"], r["statusIdTo"]) for r in _get(data, "statusValidChange")),
        gl_default={r["glAccountTypeId"]: r["glAccountId"] for r in _get(data, "glAccountTypeDefault")},
        invoice_item_gl=invoice_item_gl,
        order_scale=int(_get(arithmetic, "order.decimals")),
        invoice_scale=int(_get(arithmetic, "invoice.PURCHASE_INVOICE.decimals")),
        invoice_qty_scale=int(_get(arithmetic, "invoice.decimals")),
        ledger_scale=int(_get(arithmetic, "ledger.decimals")),
    )


def _get(data: dict, key: str):
    if key not in data:
        raise ValueError(f"reference data has no {key}")
    return data[key]
