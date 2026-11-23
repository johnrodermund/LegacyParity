from decimal import ROUND_HALF_UP, Decimal, InvalidOperation


def dec(value: Decimal | str) -> Decimal:
    if not isinstance(value, (Decimal, str)):
        raise TypeError(f"money and quantities are Decimal or str, got {value!r}")
    try:
        number = Decimal(value)
    except InvalidOperation:
        raise ValueError(f"not a number: {value!r}") from None
    if not number.is_finite():
        raise ValueError(f"not a finite number: {value!r}")
    return number


def scaled(value: Decimal, scale: int) -> Decimal:
    return value.quantize(Decimal(1).scaleb(-scale), ROUND_HALF_UP)
