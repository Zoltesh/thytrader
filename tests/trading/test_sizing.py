"""ATR risk-fraction sizing quantized to venue increments."""

from __future__ import annotations

from decimal import Context, Decimal, localcontext
from typing import TYPE_CHECKING

import pytest

from thytrader.market_data.models import MarketProduct
from thytrader.strategies.authoring import create_template_strategy
from thytrader.trading.futures_sizing import FuturesMarginTerms
from thytrader.trading.geometry import EntrySkipReason
from thytrader.trading.models import PositionSide
from thytrader.trading.sizing import (
    SizedEntry,
    size_entry,
    size_entry_or_skip,
    size_long_entry,
    size_pyramid_add_or_skip,
)

if TYPE_CHECKING:
    from thytrader.strategies.models import StrategyDefinition


def _product() -> MarketProduct:
    """Return BTC-USD increments used by Coinbase spot."""
    return MarketProduct(
        product_id="BTC-USD",
        base_currency="BTC",
        quote_currency="USD",
        price_increment=Decimal("0.01"),
        base_increment=Decimal("0.00000001"),
        quote_increment=Decimal("0.01"),
        base_min_size=Decimal("0.0001"),
        quote_min_size=Decimal("1"),
        trading_enabled=True,
    )


def test_size_long_entry_respects_risk_fraction_and_increments() -> None:
    """Quantity snaps down to the base increment and stay inside quote bounds."""
    strategy = create_template_strategy()
    sized = size_long_entry(
        strategy=strategy,
        cash=Decimal("10000"),
        entry_price=Decimal("100"),
        atr=Decimal("1"),
        product=_product(),
    )

    assert sized is not None
    assert sized.entry_price == Decimal("100.00")
    assert sized.stop_price == Decimal("98.00")
    assert sized.target_price == Decimal("104.00")
    assert sized.notional <= Decimal("100")
    assert sized.notional == sized.quantity * sized.entry_price


def test_size_long_entry_reserves_fee_inside_cash() -> None:
    """Fee-adjusted cash must cap notional so notional plus fee cannot exceed cash."""
    strategy = create_template_strategy()
    payload = strategy.model_dump(mode="python")
    payload["sizing"]["max_quote_notional"] = "100000"
    payload["portfolio_limits"]["max_strategy_exposure_fraction"] = "1"
    payload["sizing"]["risk_fraction"] = "0.25"
    limited = strategy.__class__.model_validate(payload)
    sized = size_long_entry(
        strategy=limited,
        cash=Decimal("100"),
        entry_price=Decimal("100"),
        atr=Decimal("0.01"),
        product=_product(),
        fee_rate=Decimal("0.01"),
    )
    assert sized is not None
    assert sized.notional <= Decimal("100") / Decimal("1.01")

    """Below the minimum quote notional there is no executable size."""
    strategy = create_template_strategy()
    sized = size_long_entry(
        strategy=strategy,
        cash=Decimal("1"),
        entry_price=Decimal("100"),
        atr=Decimal("1"),
        product=_product(),
    )
    assert sized is None


def test_size_short_entry_places_stop_above_and_target_below() -> None:
    """Short geometry inverts the ATR stop and reward/risk target."""
    strategy = create_template_strategy()
    sized = size_entry(
        strategy=strategy,
        cash=Decimal("10000"),
        entry_price=Decimal("100"),
        atr=Decimal("1"),
        product=_product(),
        side=PositionSide.SHORT,
    )
    assert sized is not None
    assert sized.stop_price == Decimal("102.00")
    assert sized.target_price == Decimal("96.00")
    assert sized.notional <= Decimal("100")


def _futures_margin(
    *, contract_size: str = "0.1", fee_per_contract: str = "0.01"
) -> FuturesMarginTerms:
    """Return synthetic futures margin terms for economic-guard sizing tests."""
    return FuturesMarginTerms(
        contract_size=Decimal(contract_size),
        long_rate=Decimal("0.2"),
        short_rate=Decimal("0.2"),
        maintenance_fraction=Decimal("0.8"),
        min_buffer_fraction=Decimal("0.2"),
        max_leverage=Decimal("3"),
        fee_per_contract=Decimal(fee_per_contract),
    )


def _guarded_futures_strategy(*, floor: str = "0.005") -> StrategyDefinition:
    """Return a futures-compatible strategy with an explicit net-target guard."""
    base = create_template_strategy()
    payload = base.model_dump(mode="python")
    payload["entry"]["economic_guard"] = {"minimum_net_target_return_fraction": floor}
    payload["exits"]["initial_stop"]["multiple"] = "0.5"
    payload["exits"]["take_profit"] = {"kind": "reward_risk", "multiple": "2"}
    payload["sizing"]["min_quote_notional"] = "1"
    return base.__class__.model_validate(payload)


@pytest.mark.parametrize("side", [PositionSide.LONG, PositionSide.SHORT])
def test_size_entry_or_skip_includes_futures_per_contract_fees_in_guard(
    side: PositionSide,
) -> None:
    """A futures entry clearing proportional fees still skips when contract fees break the floor."""
    strategy = _guarded_futures_strategy(floor="0.005")
    zero_fixed = _futures_margin(fee_per_contract="0")
    with_fixed = _futures_margin(fee_per_contract="0.01")

    admitted = size_entry_or_skip(
        strategy=strategy,
        cash=Decimal("10000"),
        entry_price=Decimal("14"),
        atr=Decimal("0.18"),
        product=_product(),
        fee_rate=Decimal("0.001"),
        side=side,
        margin=zero_fixed,
    )
    assert isinstance(admitted, SizedEntry)

    blocked = size_entry_or_skip(
        strategy=strategy,
        cash=Decimal("10000"),
        entry_price=Decimal("14"),
        atr=Decimal("0.18"),
        product=_product(),
        fee_rate=Decimal("0.001"),
        side=side,
        margin=with_fixed,
    )
    assert blocked is EntrySkipReason.NET_TARGET_BELOW_MINIMUM
    assert (
        size_entry(
            strategy=strategy,
            cash=Decimal("10000"),
            entry_price=Decimal("14"),
            atr=Decimal("0.18"),
            product=_product(),
            fee_rate=Decimal("0.001"),
            side=side,
            margin=with_fixed,
        )
        is None
    )

    wider = size_entry_or_skip(
        strategy=strategy,
        cash=Decimal("10000"),
        entry_price=Decimal("14"),
        atr=Decimal("0.5"),
        product=_product(),
        fee_rate=Decimal("0.001"),
        side=side,
        margin=with_fixed,
    )
    assert isinstance(wider, SizedEntry)


def test_futures_guard_in_sizing_isolates_ambient_decimal_precision() -> None:
    """Low ambient Decimal precision cannot corrupt non-terminating contract_size division."""
    strategy = _guarded_futures_strategy(floor="0.005")
    margin = _futures_margin(contract_size="0.3", fee_per_contract="0.03")
    expected = size_entry_or_skip(
        strategy=strategy,
        cash=Decimal("10000"),
        entry_price=Decimal("14"),
        atr=Decimal("0.18"),
        product=_product(),
        fee_rate=Decimal("0.001"),
        side=PositionSide.LONG,
        margin=margin,
    )
    assert expected is EntrySkipReason.NET_TARGET_BELOW_MINIMUM
    with localcontext(Context(prec=5)):
        actual = size_entry_or_skip(
            strategy=strategy,
            cash=Decimal("10000"),
            entry_price=Decimal("14"),
            atr=Decimal("0.18"),
            product=_product(),
            fee_rate=Decimal("0.001"),
            side=PositionSide.LONG,
            margin=margin,
        )
    assert actual is expected


def test_size_pyramid_add_or_skip_includes_futures_per_contract_fees() -> None:
    """Pyramid adds also enforce per-contract fixed fees when futures margin terms are supplied."""
    strategy = _guarded_futures_strategy(floor="0.005")
    result = size_pyramid_add_or_skip(
        strategy=strategy,
        cash=Decimal("10000"),
        entry_price=Decimal("14"),
        existing_stop=Decimal("13.91"),
        existing_target=Decimal("14.18"),
        product=_product(),
        fee_rate=Decimal("0.001"),
        side=PositionSide.LONG,
        margin=_futures_margin(fee_per_contract="0.01"),
    )
    assert result is EntrySkipReason.NET_TARGET_BELOW_MINIMUM
