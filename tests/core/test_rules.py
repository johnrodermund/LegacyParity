from dataclasses import replace

import pytest

from legacy_parity.core import rules


@pytest.fixture
def registry(monkeypatch):
    monkeypatch.setattr(rules, "ALL", {})


def test_rule_is_registered_with_its_source(registry):
    @rules.rule("X1", when="test", does="doubles", source="File.java 1-2")
    def double(n):
        return n * 2

    assert double(2) == 4
    assert (rules.ALL["X1"].does, rules.ALL["X1"].source) == ("doubles", "File.java 1-2")


def test_repeated_rule_id_rejected(registry):
    rules.rule("X1", when="", does="", source="File.java 1")(lambda: None)
    with pytest.raises(ValueError, match="X1"):
        rules.rule("X1", when="", does="", source="File.java 1")(lambda: None)


def test_rule_can_be_switched_off(registry):
    @rules.rule("X1", when="test", does="doubles", source="File.java 1-2")
    def double(n):
        return n * 2

    rules.ALL["X1"] = replace(rules.ALL["X1"], run=lambda n: None)
    assert double(2) is None
