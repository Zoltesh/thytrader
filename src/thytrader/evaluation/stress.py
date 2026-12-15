"""Deterministic candle-based stresses; these are assumptions, not queue observations."""

from decimal import Decimal
from typing import TYPE_CHECKING

from pydantic import BaseModel, ConfigDict, Field, field_validator

from thytrader.evaluation.spot_rules import SpotProductRules
from thytrader.market_data.no_trade import is_no_trade_bar

if TYPE_CHECKING:
    from thytrader.market_data.models import Candle


class ExecutionStress(BaseModel):
    """Delay entries, require maker penetration, and cap entry fill with remainder canceled.

    Latency counts additional completed bars after the signal; normal execution already
    waits until the next bar. Penetration applies to entries and take-profits. A partial
    entry fills once at the modeled maker price and cancels the unfilled remainder.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)
    entry_latency_bars: int = Field(default=0, strict=True, ge=0, le=100)
    maker_penetration_bps: str = Field(
        default="0", strict=True, pattern=r"^(?:0|[1-9][0-9]*)(?:\.[0-9]+)?$"
    )
    entry_fill_fraction: str = Field(
        default="1", strict=True, pattern=r"^(?:0|[1-9][0-9]*)(?:\.[0-9]+)?$"
    )

    max_entry_volume_fraction: str | None = Field(
        default=None,
        strict=True,
        max_length=64,
        pattern=r"^(?:0|1)(?:\.[0-9]+)?$",
        exclude_if=lambda value: value is None,
    )

    spot_product_rules: tuple[SpotProductRules, ...] | None = Field(
        default=None,
        min_length=1,
        max_length=64,
        exclude_if=lambda value: value is None,
    )

    @field_validator("spot_product_rules")
    @classmethod
    def ordered_spot_rules(
        cls,
        rules: tuple[SpotProductRules, ...] | None,
    ) -> tuple[SpotProductRules, ...] | None:
        """Bind each market once in canonical product order."""
        if rules is not None:
            ids = [rule.product_id for rule in rules]
            if ids != sorted(set(ids)):
                raise ValueError("spot_product_rules must be unique and sorted by product_id")
        return rules

    @field_validator("max_entry_volume_fraction")
    @classmethod
    def bounded_volume_fraction(cls, value: str | None) -> str | None:
        """A spot entry can participate in up to this fraction of the bar's base volume."""
        if value is not None and not 0 < Decimal(value) <= 1:
            raise ValueError("max_entry_volume_fraction must be greater than 0 and at most 1")
        return value

    @field_validator("maker_penetration_bps")
    @classmethod
    def bounded_penetration(cls, value: str) -> str:
        """Keep the disclosed candle penetration within one thousand basis points."""
        if Decimal(value) > 1000:
            raise ValueError("maker_penetration_bps must be at most 1000")
        return value

    @field_validator("entry_fill_fraction")
    @classmethod
    def bounded_fill(cls, value: str) -> str:
        """Require a positive fraction no greater than the posted quantity."""
        if not 0 < Decimal(value) <= 1:
            raise ValueError("entry_fill_fraction must be greater than 0 and at most 1")
        return value


def maker_touched(
    *, candle: Candle, price: Decimal, buy: bool, stress: ExecutionStress | None
) -> bool:
    """Require deterministic adverse penetration while executing at the posted limit."""
    if is_no_trade_bar(candle):
        return False
    buffer = Decimal(0) if stress is None else Decimal(stress.maker_penetration_bps) / 10_000
    return candle.low <= price * (1 - buffer) if buy else candle.high >= price * (1 + buffer)
