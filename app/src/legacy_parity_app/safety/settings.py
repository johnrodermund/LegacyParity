"""Start-up settings. No request can change them."""

import os
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation


@dataclass(frozen=True)
class Settings:
    safety: bool = True
    approval_limit: Decimal = Decimal("5000")

    @classmethod
    def from_env(cls) -> "Settings":
        safety = os.environ.get("PARITY_SAFETY", "on")
        if safety not in ("on", "off"):
            raise ValueError(f"PARITY_SAFETY must be on or off, not {safety!r}")
        raw = os.environ.get("PARITY_APPROVAL_LIMIT", "5000")
        try:
            limit = Decimal(raw)
        except InvalidOperation:
            raise ValueError(f"PARITY_APPROVAL_LIMIT isn't a number: {raw!r}") from None
        if not limit.is_finite() or limit <= 0:
            raise ValueError(f"PARITY_APPROVAL_LIMIT must be above zero: {raw!r}")
        return cls(safety=safety == "on", approval_limit=limit)
