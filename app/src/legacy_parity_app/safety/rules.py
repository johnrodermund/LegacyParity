"""The safety rules. Each refuses or holds an action before the core runs; `docs/intended-differences.md` lists each."""

from dataclasses import dataclass
from typing import Literal


@dataclass(frozen=True)
class SafetyRule:
    id: str
    kind: Literal["refuse", "hold"]
    code: str
    summary: str


RULES = (
    SafetyRule("S1", "refuse", "OVER_RECEIPT", "Receiving more than was ordered"),
    SafetyRule("S2", "hold", "PRICE_CHANGE_NEEDS_APPROVAL", "A receipt cost or invoice price other than the order price"),
    SafetyRule("S3", "refuse", "MATCH_FAILED", "The vendor invoice doesn't match the order, receipts and invoice"),
    SafetyRule("S4", "refuse", "MATCH_REQUIRED", "Marking an invoice ready without a passing, current match"),
    SafetyRule("S5", "hold", "APPROVAL_LIMIT", "Approving an order at or above the approval limit"),
    SafetyRule("S6", "refuse", "TRANSITION_NOT_ALLOWED", "A status move that undoes a posted invoice"),
    SafetyRule("S7", "refuse", "REPEATED_REFUSAL", "The same refused request a third time"),
)
BY_ID = {r.id: r for r in RULES}
