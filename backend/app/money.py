from __future__ import annotations

from decimal import Decimal, InvalidOperation

USD_SCALE = 2
ASSET_SCALE = 6


class MoneyError(ValueError):
    pass


def parse_amount(value: str, scale: int) -> tuple[str, int]:
    if not isinstance(value, str) or not value or len(value) > 40:
        raise MoneyError("Amount must be a bounded decimal string")
    try:
        amount = Decimal(value)
    except InvalidOperation as exc:
        raise MoneyError("Invalid decimal amount") from exc
    if not amount.is_finite() or amount <= 0:
        raise MoneyError("Amount must be finite and positive")
    quantum = Decimal(1).scaleb(-scale)
    if amount != amount.quantize(quantum):
        raise MoneyError("Amount exceeds supported precision")
    base_units = int(amount.scaleb(scale))
    return f"{amount:.{scale}f}", base_units


def calculate_exact_mock_crypto(amount_usd: str) -> tuple[str, int]:
    usd, usd_cents = parse_amount(amount_usd, USD_SCALE)
    crypto, base_units = parse_amount(usd, ASSET_SCALE)
    if Decimal(crypto) != Decimal(usd):
        raise MoneyError("Mock quote must preserve exact value")
    return crypto, base_units
