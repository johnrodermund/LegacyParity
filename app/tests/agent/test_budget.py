from decimal import Decimal
from types import SimpleNamespace

import pytest

from legacy_parity_app.agent.budget import Budget, OverBudget, cost, estimate_tokens
from legacy_parity_app.agent.settings import AgentSettings


def test_haiku_cost_short_and_long():
    assert cost("claude-haiku-5-5", 50_000, 10_000) == Decimal("0.01")
    assert cost("claude-haiku-5-5", 100_001, 0) == Decimal("100001") * Decimal("0.50") / 1_000_000


def test_cache_reads_are_a_tenth():
    assert cost("claude-haiku-5-5", 0, 0, cache_read=50_000) == Decimal("0.0005")


def test_cache_writes_cost_more():
    assert cost("claude-haiku-5-5", 0, 0, cache_write=50_000) == Decimal("0.00625")


def test_budget_refuses_a_call_that_could_pass_the_cap():
    b = Budget(Decimal("0.001"))
    with pytest.raises(OverBudget):
        b.check("claude-haiku-5-5", prompt_tokens=1_000, max_tokens=16_000)  # worst case 0.0081


def test_budget_allows_and_adds():
    b = Budget(Decimal("1"))
    b.check("claude-haiku-5-5", prompt_tokens=1_000, max_tokens=16_000)
    usage = SimpleNamespace(input_tokens=50_000, output_tokens=0, cache_read_input_tokens=None, cache_creation_input_tokens=None)
    b.add("claude-haiku-5-5", usage)
    assert b.spent == Decimal("0.005")


def test_estimate_is_generous():
    assert estimate_tokens({"a": "x" * 100}) >= 50


def test_from_env_defaults(monkeypatch):
    for name in ("PARITY_MODEL", "PARITY_EFFORT", "LLM_BUDGET_USD"):
        monkeypatch.delenv(name, raising=False)
    s = AgentSettings.from_env()
    assert (s.model, s.effort, s.budget_usd, s.max_turns) == ("claude-haiku-5-5", "medium", Decimal("5"), 25)


def test_from_env_rejects_unknown_model(monkeypatch):
    monkeypatch.setenv("PARITY_MODEL", "claude-unknown")
    with pytest.raises(ValueError, match="no price"):
        AgentSettings.from_env()


def test_from_env_rejects_unknown_effort(monkeypatch):
    monkeypatch.setenv("PARITY_EFFORT", "extreme")
    with pytest.raises(ValueError, match="effort"):
        AgentSettings.from_env()
