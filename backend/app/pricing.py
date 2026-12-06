from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from .money import MoneyError, parse_amount


class PricingError(ValueError):
    pass


@dataclass(frozen=True)
class ProductQuote:
    product_id: str
    original_price_usd: str
    discount_usd: str
    offer_id: str | None
    final_payable_usd: str
    source: str = "mock-znq-pricing"
    version: str = "mock-v1"


class MockZnqPricingService:
    """Trusted development fixture standing in for the authenticated ZNQ pricing contract."""

    _catalog = {
        "mock-product-60": {
            "original_price_usd": "60.00",
            "discount_usd": "10.00",
            "offer_id": "MOCK-OFFER-10",
            "final_payable_usd": "50.00",
        }
    }

    def quote(self, product_id: str) -> ProductQuote:
        record = self._catalog.get(product_id)
        if record is None:
            raise PricingError("Unknown product")
        try:
            original, _ = parse_amount(record["original_price_usd"], 2)
            discount, _ = parse_amount(record["discount_usd"], 2) if Decimal(record["discount_usd"]) > 0 else ("0.00", 0)
            final, _ = parse_amount(record["final_payable_usd"], 2)
        except (MoneyError, ArithmeticError, ValueError) as exc:
            raise PricingError("Invalid trusted price response") from exc
        if Decimal(original) - Decimal(discount) != Decimal(final):
            raise PricingError("Trusted pricing response is internally inconsistent")
        return ProductQuote(product_id, original, discount, record["offer_id"], final)
