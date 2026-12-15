"""Exact prospective order economics shared by research and runtime entry gates."""

from decimal import Context, Decimal, localcontext
from typing import TYPE_CHECKING, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from thytrader.strategies.economic_guard import (
    EconomicDecimal,
    EconomicEntryGuard,
    _decimal_text,
)

if TYPE_CHECKING:
    from thytrader.trading.models import PositionSide

__all__ = [
    "EconomicDecimal",
    "EconomicEntryGuard",
    "EconomicPreflight",
    "EconomicPreflightRequest",
    "economic_preflight",
    "net_target_return",
    "target_guard_allows",
]

_ZERO = Decimal(0)
_MAX_FEE_PER_CONTRACT = Decimal(100)


class EconomicPreflightRequest(BaseModel):
    """Read-only modeled entry and exit prices; rates are supplied assumptions.

    ``stop_price`` is the executable trigger price (bid for longs, ask for shorts),
    matching the backtest broker's non-gap stop convention where ``spread_bps`` shifts
    trigger sensitivity against raw OHLC while ``fixed_slippage_bps`` degrades the fill.
    Optional futures ``contract_size`` and ``fee_per_contract`` add fixed per-contract
    fees to both entry and exit legs.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)
    side: Literal["long", "short"] = "long"
    entry_price: EconomicDecimal
    quantity: EconomicDecimal = "1"
    stop_price: EconomicDecimal
    target_price: EconomicDecimal | None = None
    maker_fee_rate: EconomicDecimal
    taker_fee_rate: EconomicDecimal
    fixed_slippage_bps: EconomicDecimal = "0"
    spread_bps: EconomicDecimal = "0"
    contract_size: EconomicDecimal | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    fee_per_contract: EconomicDecimal | None = Field(
        default=None, exclude_if=lambda value: value is None
    )

    @field_validator("entry_price", "quantity", "stop_price", "target_price", "contract_size")
    @classmethod
    def positive_price(cls, value: str | None) -> str | None:
        """Reject zero prices, quantities, and contract sizes at the HTTP boundary."""
        if value is not None and Decimal(value) <= 0:
            raise ValueError("prices, quantity, and contract_size must be positive")
        return value

    @field_validator("maker_fee_rate", "taker_fee_rate")
    @classmethod
    def bounded_fee(cls, value: str) -> str:
        """Use the same supported ten-percent fee bound as research."""
        if Decimal(value) > Decimal("0.1"):
            raise ValueError("fee rates must be at most 0.1")
        return value

    @field_validator("fixed_slippage_bps", "spread_bps")
    @classmethod
    def bounded_stress(cls, value: str) -> str:
        """Reject stress assumptions beyond the supported research bound."""
        if Decimal(value) > 1000:
            raise ValueError("stress basis points must be at most 1000")
        return value

    @field_validator("fee_per_contract")
    @classmethod
    def bounded_contract_fee(cls, value: str | None) -> str | None:
        """Use the same supported per-contract USD fee bound as research."""
        if value is not None and Decimal(value) > _MAX_FEE_PER_CONTRACT:
            raise ValueError("fee_per_contract must be at most 100")
        return value

    @model_validator(mode="after")
    def require_contract_size_for_contract_fee(self) -> Self:
        """A per-contract fee requires contract_size to convert into base-unit cost."""
        if self.fee_per_contract is not None and self.contract_size is None:
            raise ValueError("contract_size is required when fee_per_contract is set")
        return self


class EconomicPreflight(BaseModel):
    """Modeled quote PnL including both fees, with no submission or fill guarantee."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    entry_notional: str
    entry_fee: str
    maker_break_even_price: str
    net_target_quote_pnl: str | None
    net_target_return_fraction: str | None
    net_stop_quote_pnl: str
    target_clears_costs: bool | None
    assumptions: Literal["maker_entry_maker_target_taker_stop"] = (
        "maker_entry_maker_target_taker_stop"
    )


def net_target_return(
    *,
    side: Literal["long", "short"] | PositionSide,
    entry: Decimal,
    target: Decimal,
    fee: Decimal,
    fee_per_unit: Decimal = _ZERO,
) -> Decimal:
    """Return maker-target profit after rate and per-unit fees per unit entry notional."""
    if fee_per_unit < 0:
        raise ValueError("fee_per_unit must be non-negative")
    with localcontext(Context(prec=64)):
        gross = target - entry if side == "long" else entry - target
        return (gross - (entry + target) * fee - 2 * fee_per_unit) / entry


def target_guard_allows(
    guard: EconomicEntryGuard | None,
    *,
    side: Literal["long", "short"] | PositionSide,
    entry: Decimal,
    target: Decimal | None,
    fee: Decimal,
    fee_per_unit: Decimal = _ZERO,
) -> bool:
    """An enabled gate requires a known target; an omitted gate preserves behavior."""
    if guard is None:
        return True
    if target is None:
        return False
    return net_target_return(
        side=side, entry=entry, target=target, fee=fee, fee_per_unit=fee_per_unit
    ) >= Decimal(guard.minimum_net_target_return_fraction)


def economic_preflight(request: EconomicPreflightRequest) -> EconomicPreflight:
    """Calculate maker TP and non-gap taker stop economics without changing orders."""
    with localcontext(Context(prec=64)):
        return _calculate_preflight(request)


def _calculate_preflight(request: EconomicPreflightRequest) -> EconomicPreflight:
    """Compute prices and quote amounts under the shared simulator precision."""
    entry, quantity = Decimal(request.entry_price), Decimal(request.quantity)
    maker, taker = Decimal(request.maker_fee_rate), Decimal(request.taker_fee_rate)
    fee_per_unit = (
        _ZERO
        if request.fee_per_contract is None or request.contract_size is None
        else Decimal(request.fee_per_contract) / Decimal(request.contract_size)
    )
    direction = Decimal(1) if request.side == "long" else Decimal(-1)
    stop = Decimal(request.stop_price)
    target = None if request.target_price is None else Decimal(request.target_price)
    if direction * (entry - stop) <= 0 or (
        target is not None and direction * (target - entry) <= 0
    ):
        raise ValueError("stop and target must lie on the correct sides of entry")
    slippage = Decimal(request.fixed_slippage_bps) / 10_000
    stop_fill = stop * (1 - direction * slippage)
    stop_pnl = (
        direction * (stop_fill - entry) - entry * maker - stop_fill * taker - 2 * fee_per_unit
    ) * quantity
    net = (
        None
        if target is None
        else net_target_return(
            side=request.side, entry=entry, target=target, fee=maker, fee_per_unit=fee_per_unit
        )
    )
    target_pnl = (
        None
        if target is None
        else (direction * (target - entry) - (entry + target) * maker - 2 * fee_per_unit) * quantity
    )
    break_even = (entry * (1 + direction * maker) + direction * 2 * fee_per_unit) / (
        1 - direction * maker
    )
    return EconomicPreflight(
        entry_notional=_decimal_text(entry * quantity),
        entry_fee=_decimal_text((entry * maker + fee_per_unit) * quantity),
        maker_break_even_price=_decimal_text(break_even),
        net_target_quote_pnl=None if target_pnl is None else _decimal_text(target_pnl),
        net_target_return_fraction=None if net is None else _decimal_text(net),
        net_stop_quote_pnl=_decimal_text(stop_pnl),
        target_clears_costs=None if net is None else net > 0,
    )
