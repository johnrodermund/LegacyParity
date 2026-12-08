"""Model prices and a spend cap that refuses a call whose worst case could pass it."""

import json
import math
from dataclasses import dataclass
from decimal import Decimal

MTOK = Decimal(1_000_000)


@dataclass(frozen=True)
class Price:
    input_per_mtok: Decimal
    output_per_mtok: Decimal
    long_input_per_mtok: Decimal
    long_output_per_mtok: Decimal
    long_above_tokens: int


# Per million tokens, from the claude-api skill's model table (cached 2026-11-03).
PRICES = {
    "claude-haiku-5-5": Price(Decimal("0.10"), Decimal("0.50"), Decimal("0.50"), Decimal("2.50"), 100_000),
    "claude-sonnet-5-5": Price(Decimal("2"), Decimal("10"), Decimal("2"), Decimal("10"), 100_000),
}


class OverBudget(Exception):
    pass


def cost(model: str, input_tokens: int, output_tokens: int, cache_read: int = 0, cache_write: int = 0) -> Decimal:
    price = PRICES[model]
    long = input_tokens + cache_read + cache_write > price.long_above_tokens
    rate_in = price.long_input_per_mtok if long else price.input_per_mtok
    rate_out = price.long_output_per_mtok if long else price.output_per_mtok
    weighted = Decimal(input_tokens) + Decimal(cache_read) * Decimal("0.1") + Decimal(cache_write) * Decimal("1.25")
    return (weighted * rate_in + Decimal(output_tokens) * rate_out) / MTOK


def estimate_tokens(payload: object) -> int:
    """Deliberately high (two characters a token), so the cap errs on the safe side."""
    return math.ceil(len(json.dumps(payload, default=str)) / 2)


def usage_cost(model: str, usage) -> Decimal:
    return cost(
        model,
        usage.input_tokens,
        usage.output_tokens,
        usage.cache_read_input_tokens or 0,
        usage.cache_creation_input_tokens or 0,
    )


class Budget:
    def __init__(self, limit: Decimal):
        self.limit = limit
        self.spent = Decimal(0)

    def check(self, model: str, prompt_tokens: int, max_tokens: int) -> None:
        worst = self.spent + cost(model, prompt_tokens, max_tokens)
        if worst > self.limit:
            raise OverBudget(f"a call could cost up to ${worst:.4f} in total, above the ${self.limit} cap (LLM_BUDGET_USD)")

    def add(self, model: str, usage) -> None:
        self.spent += usage_cost(model, usage)
