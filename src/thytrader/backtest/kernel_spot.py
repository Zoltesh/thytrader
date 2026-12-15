"""Venue-constrained spot runs share entry sizing with paper and live."""

from __future__ import annotations

from dataclasses import replace
from decimal import Decimal
from typing import TYPE_CHECKING

from thytrader.backtest.kernel_atr import _indicator_value
from thytrader.backtest.kernel_state import BacktestSimulationError, _PendingEntry
from thytrader.trading.geometry import EntrySkipReason
from thytrader.trading.models import PositionSide
from thytrader.trading.sizing import (
    quantize_to_increment,
    size_entry_or_skip,
    size_pyramid_add_or_skip,
)
from thytrader.trading.spot_sizing import spot_size_skip

if TYPE_CHECKING:
    from thytrader.backtest.kernel_state import _Position
    from thytrader.backtest.models import BacktestTrade
    from thytrader.evaluation.stress import ExecutionStress
    from thytrader.evaluation.trace import SignalTraceRecord
    from thytrader.market_data.models import MarketProduct
    from thytrader.strategies.models import StrategyDefinition


def pinned_spot_product(stress: ExecutionStress | None, product_id: str) -> MarketProduct | None:
    """Each child of a study or portfolio can use the same frozen catalog."""
    if stress is None or stress.spot_product_rules is None:
        return None
    for rule in stress.spot_product_rules:
        if rule.product_id == product_id:
            return rule.market_product()
    raise BacktestSimulationError(
        f"spot_product_rules must cover all traded products, missing {product_id}"
    )


def size_spot_order(
    record: SignalTraceRecord,
    *,
    strategy: StrategyDefinition,
    product: MarketProduct,
    position: _Position | None,
    limit_price: Decimal,
    cash: Decimal,
    fee: Decimal,
    exposure_room: Decimal | None,
) -> _PendingEntry | EntrySkipReason:
    """Snap levels before computing risk, including when replacing a working order."""
    side = PositionSide(strategy.entry.side)
    if position is None:
        order = size_entry_or_skip(
            strategy=strategy,
            cash=cash,
            entry_price=limit_price,
            product=product,
            atr=_indicator_value(record, strategy.exits.initial_stop.atr_indicator),
            fee_rate=fee,
            side=side,
        )
    else:
        order = size_pyramid_add_or_skip(
            strategy=strategy,
            cash=cash,
            entry_price=limit_price,
            product=product,
            existing_stop=position.stop_price,
            existing_target=position.target_price,
            fee_rate=fee,
            side=side,
        )
    if isinstance(order, EntrySkipReason):
        return order
    requested = (
        cash * Decimal(strategy.sizing.risk_fraction) / abs(order.entry_price - order.stop_price)
    )
    pending = _PendingEntry(
        signal=record,
        quantity=order.quantity,
        limit_price=order.entry_price,
        stop_price=order.stop_price,
        target_price=order.target_price,
        waited_bars=0,
        side=strategy.entry.side,
        is_pyramid_add=position is not None,
        maker_fee_rate=fee,
        size_capped=quantize_to_increment(requested, product.base_increment) > order.quantity,
    )
    if exposure_room is None or order.notional <= exposure_room:
        return pending
    return clamp_spot_order(
        pending,
        quantity=max(Decimal(0), exposure_room) / order.entry_price,
        product=product,
        minimum=Decimal(strategy.sizing.min_quote_notional),
    )


def clamp_spot_order(
    pending: _PendingEntry, *, quantity: Decimal, product: MarketProduct, minimum: Decimal
) -> _PendingEntry | EntrySkipReason:
    """Recheck all minimums after a budget trim or a reprice remainder cap."""
    rounded = quantize_to_increment(min(pending.quantity, quantity), product.base_increment)
    skip = spot_size_skip(
        quantity=rounded,
        entry_price=pending.limit_price,
        stop_price=pending.stop_price,
        target_price=pending.target_price,
        side=PositionSide(pending.side),
        product=product,
        minimum=minimum,
    )
    if skip is not None:
        return skip
    return replace(
        pending, quantity=rounded, size_capped=pending.size_capped or rounded < pending.quantity
    )


def check_spot_exit(product: MarketProduct | None, trade: BacktestTrade) -> None:
    """A volume-capped partial or a gap can defeat the precheck. Never invent a sale."""
    if product is not None and (
        Decimal(trade.exit.quantity) < product.base_min_size
        or Decimal(trade.exit.notional) < product.quote_min_size
    ):
        raise BacktestSimulationError(
            f"{product.product_id} exit below pinned spot minimum after fills or a price move."
        )
