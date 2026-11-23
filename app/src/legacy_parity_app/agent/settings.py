"""The agent's settings, from the environment."""

import os
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation

from legacy_parity_app.agent.budget import PRICES

EFFORTS = ("low", "medium", "high", "xhigh", "max")


@dataclass(frozen=True)
class AgentSettings:
    model: str = "claude-haiku-5-5"
    effort: str = "medium"
    budget_usd: Decimal = Decimal("5")
    max_turns: int = 25
    max_prompt_tokens: int = 90_000
    max_tokens: int = 16_000

    @classmethod
    def from_env(cls) -> "AgentSettings":
        model = os.environ.get("PARITY_MODEL", cls.model)
        effort = os.environ.get("PARITY_EFFORT", cls.effort)
        if model not in PRICES:
            raise ValueError(f"PARITY_MODEL {model!r} has no price: use one of {', '.join(PRICES)}")
        if effort not in EFFORTS:
            raise ValueError(f"PARITY_EFFORT {effort!r} is not an effort: use one of {', '.join(EFFORTS)}")
        try:
            budget = Decimal(os.environ.get("LLM_BUDGET_USD", str(cls.budget_usd)))
        except InvalidOperation:
            raise ValueError("LLM_BUDGET_USD is not a number") from None
        return cls(model=model, effort=effort, budget_usd=budget)
