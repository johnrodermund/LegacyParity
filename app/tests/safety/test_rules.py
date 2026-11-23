from decimal import Decimal

import pytest

from legacy_parity_app.safety.errors import num
from legacy_parity_app.safety.rules import RULES
from legacy_parity_app.safety.settings import Settings

from ..conftest import ROOT


def test_rules_are_s1_to_s7():
    assert [(r.id, r.kind, r.code) for r in RULES] == [
        ("S1", "refuse", "OVER_RECEIPT"),
        ("S2", "hold", "PRICE_CHANGE_NEEDS_APPROVAL"),
        ("S3", "refuse", "MATCH_FAILED"),
        ("S4", "refuse", "MATCH_REQUIRED"),
        ("S5", "hold", "APPROVAL_LIMIT"),
        ("S6", "refuse", "TRANSITION_NOT_ALLOWED"),
        ("S7", "refuse", "REPEATED_REFUSAL"),
    ]


@pytest.mark.xfail(strict=True, reason="sections are added with their rules; S7 comes in Task 5")
def test_every_rule_has_an_intended_difference():
    text = (ROOT / "docs/intended-differences.md").read_text(encoding="utf-8")
    assert [r.id for r in RULES if f"## {r.id} " not in text] == []


def test_settings_default_to_safety_on(monkeypatch):
    monkeypatch.delenv("PARITY_SAFETY", raising=False)
    monkeypatch.delenv("PARITY_APPROVAL_LIMIT", raising=False)
    assert Settings.from_env() == Settings(safety=True, approval_limit=Decimal("5000"))


def test_settings_read_off_and_a_limit(monkeypatch):
    monkeypatch.setenv("PARITY_SAFETY", "off")
    monkeypatch.setenv("PARITY_APPROVAL_LIMIT", "1000.50")
    assert Settings.from_env() == Settings(safety=False, approval_limit=Decimal("1000.50"))


def test_settings_refuse_an_unknown_safety_value(monkeypatch):
    monkeypatch.setenv("PARITY_SAFETY", "maybe")
    with pytest.raises(ValueError):
        Settings.from_env()


def test_settings_refuse_a_bad_limit(monkeypatch):
    monkeypatch.setenv("PARITY_APPROVAL_LIMIT", "lots")
    with pytest.raises(ValueError):
        Settings.from_env()


@pytest.mark.parametrize("value, text", [("10.000000", "10"), ("33.333", "33.333"), ("100", "100"), ("0.500", "0.5")])
def test_num_drops_trailing_zeros_only(value, text):
    assert num(Decimal(value)) == text
