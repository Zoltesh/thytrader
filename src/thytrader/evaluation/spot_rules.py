"""Explicit venue assumptions for reproducible spot simulations."""

from decimal import Decimal
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, field_validator

from thytrader.market_data.models import MarketProduct
from thytrader.market_data.products import SPOT_PRODUCT_ID_PATTERN, parse_spot_product_id

_Step = Annotated[str, Field(strict=True, pattern=r"^(?:0|[1-9][0-9]{0,17})(?:\.[0-9]{1,18})?$")]


class SpotProductRules(BaseModel):
    """A snapshot supplied by the researcher, never a lookup of today's market."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    product_id: str = Field(pattern=SPOT_PRODUCT_ID_PATTERN)
    price_increment: _Step
    base_increment: _Step
    quote_increment: _Step
    base_min_size: _Step
    quote_min_size: _Step

    @field_validator(
        "price_increment", "base_increment", "quote_increment", "base_min_size", "quote_min_size"
    )
    @classmethod
    def positive_size(cls, value: str) -> str:
        """All pinned increments and minimums must be strictly positive."""
        if Decimal(value) <= 0:
            raise ValueError("spot increments and minimums must be positive")
        return value

    def market_product(self) -> MarketProduct:
        """Build the same value object used by the paper and live sizer."""
        base, quote = parse_spot_product_id(self.product_id)
        return MarketProduct(
            product_id=self.product_id,
            base_currency=base,
            quote_currency=quote,
            price_increment=Decimal(self.price_increment),
            base_increment=Decimal(self.base_increment),
            quote_increment=Decimal(self.quote_increment),
            base_min_size=Decimal(self.base_min_size),
            quote_min_size=Decimal(self.quote_min_size),
            trading_enabled=True,
        )
