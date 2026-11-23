from decimal import Decimal

import pytest

from legacy_parity.core.money import dec, scaled


@pytest.mark.parametrize(
    ("value", "scale", "want"),
    [
        ("99.999", 2, "100.00"),
        ("0.005", 2, "0.01"),
        ("-0.005", 2, "-0.01"),
        ("33.3334", 3, "33.333"),
        ("20", 3, "20.000"),
    ],
)
def test_rounds_half_up(value, scale, want):
    assert str(scaled(Decimal(value), scale)) == want


def test_two_step_rounding_differs_from_one():  # why ledger amounts round at 4, then 2
    assert scaled(scaled(Decimal("0.00495"), 4), 2) == Decimal("0.01") != scaled(Decimal("0.00495"), 2)


@pytest.mark.parametrize("bad", [20.0, 20, True, None])
def test_only_decimals_and_strings(bad):
    with pytest.raises(TypeError):
        dec(bad)


@pytest.mark.parametrize("bad", ["NaN", "Infinity", "-Infinity", "ten", ""])
def test_not_a_finite_number_rejected(bad):
    with pytest.raises(ValueError, match="number"):
        dec(bad)


def test_strings_and_decimals_accepted():
    assert dec("20.50") == dec(Decimal("20.5")) == Decimal("20.5")
