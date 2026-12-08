"""Typed problems an agent can act on: a code, whether to retry, details and next steps."""

from dataclasses import dataclass, field
from decimal import Decimal

from legacy_parity.core.errors import NotRecorded, Refused


@dataclass
class Problem(Exception):
    code: str
    message: str = ""
    retryable: bool = False
    details: dict = field(default_factory=dict)
    next_steps: list[str] = field(default_factory=list)

    def __str__(self) -> str:
        return f"{self.code}: {self.message}" if self.message else self.code


class Blocked(Problem):
    """Refused by a safety rule."""


class Held(Problem):
    """Stored for a person to release or reject. `details["hold_id"]` names the hold."""


def from_core(e: Refused | NotRecorded) -> Problem:
    if isinstance(e, Refused):
        return Problem(e.code, str(e))
    return Problem("NOT_SUPPORTED", str(e), next_steps=["ask a person: this path isn't supported"])


def num(value: Decimal) -> str:
    """A quantity or price as text, without trailing zeros: 10.000000 is "10"."""
    return format(value.normalize(), "f")
