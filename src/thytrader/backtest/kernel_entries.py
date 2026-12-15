"""Entries of the backtest kernel: resting, gating, sizing, and matching close limits.

A matched signal rests a post-only limit at the signal close (or is counted under
one skip reason); a later bar fills, waits, cancels, or reprices it. Sizing uses ATR
risk bounded by strategy, exposure, and cash caps, including pyramid adds.

``max_strategy_exposure_fraction`` is one budget for a whole spot document: open inventory
and working entries or adds on every product book count against it. An add rests only
while no take-profit is working, as paper's ``PENDING_EXIT`` phase blocks adds.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from decimal import Decimal
from typing import TYPE_CHECKING

from thytrader.backtest.kernel_atr import _indicator_value, _optional_indicator_value
from thytrader.backtest.kernel_fills import _fill_resting_entry
from thytrader.backtest.kernel_futures import _size_contracts
from thytrader.backtest.kernel_spot import clamp_spot_order, size_spot_order
from thytrader.backtest.kernel_state import (
    PositionSide,
    _Book,
    _Costs,
    _PendingEntry,
    _Position,
    _Tally,
)
from thytrader.backtest.models import BacktestGateReason
from thytrader.evaluation.stress import maker_touched
from thytrader.evaluation.trace import EntryConditionOutcome, SignalTraceRecord
from thytrader.market_data.no_trade import is_no_trade_bar
from thytrader.strategies.models import StrategyDefinition, can_pyramid_add, reward_risk_multiple
from thytrader.trading.economics import target_guard_allows
from thytrader.trading.geometry import EntrySkipReason, entry_levels
from thytrader.trading.models import PositionSide as RuntimePositionSide
from thytrader.trading.sizing import quantize_to_increment

if TYPE_CHECKING:
    from collections.abc import Iterable

    from thytrader.backtest.kernel_state import _FuturesTerms
    from thytrader.market_data.models import Candle, MarketProduct


_CASH_CAP_HEADROOM = Decimal("1e-12")
"""Fraction of fee-adjusted cash a cash-capped entry leaves unspent, so it always funds."""


@dataclass(frozen=True, slots=True)
class _SizedNotional:
    """ATR-risk notional after the strategy, exposure, and cash caps, and whether one bound."""

    notional: Decimal
    capped: bool


def _match_entry(
    book: _Book,
    candle: Candle,
    *,
    offset: int,
    strategy: StrategyDefinition,
    costs: _Costs,
    cash: Decimal,
    tally: _Tally,
    exposure_room: Decimal | None = None,
) -> Decimal:
    """Fill a resting limit when the closed bar trades through, else wait, cancel, or reprice."""
    pending = book.pending
    if pending is None:
        return cash
    if book.position is not None and not pending.is_pyramid_add:
        return cash
    latency = 0 if costs.execution_stress is None else costs.execution_stress.entry_latency_bars
    if pending.waited_bars < latency:
        book.pending = replace(pending, waited_bars=pending.waited_bars + 1)
        return cash
    traded_through = maker_touched(
        candle=candle,
        price=pending.limit_price,
        buy=pending.side == "long",
        stress=costs.execution_stress,
    )
    if traded_through:
        book.pending = None
        matched = _matched_quantity(
            pending,
            candle,
            costs=costs,
            exposure_room=exposure_room,
            product=book.spot_product,
            minimum=Decimal(strategy.sizing.min_quote_notional),
        )
        if matched is None:
            tally.entries_refused_at_fill += 1
            return cash
        return _fill_resting_entry(
            book, matched, candle, offset=offset, costs=costs, cash=cash, tally=tally
        )
    if is_no_trade_bar(candle):
        tally.no_trade_entries_waited += 1
    waited = pending.waited_bars + 1
    if waited - latency < strategy.execution.max_entry_wait_bars:
        book.pending = replace(pending, waited_bars=waited)
        return cash
    if strategy.execution.on_unfilled_entry == "reprice":
        replacement = _replacement(
            book,
            pending,
            candle,
            strategy=strategy,
            costs=costs,
            cash=cash,
            exposure_room=exposure_room,
        )
        if replacement is not None:
            book.pending = replacement
            tally.entries_repriced += 1
            return cash
    book.pending = None
    book.cooldown_bars = max(strategy.entry.cooldown_bars, 1)
    tally.entries_expired += 1
    return cash


def _matched_quantity(
    pending: _PendingEntry,
    candle: Candle,
    *,
    costs: _Costs,
    exposure_room: Decimal | None,
    minimum: Decimal,
    product: MarketProduct | None = None,
) -> _PendingEntry | None:
    """Recheck the remaining shared budget, then model any smaller partial execution."""
    quantity = pending.quantity
    if exposure_room is not None and quantity * pending.limit_price > exposure_room:
        if exposure_room < minimum or exposure_room <= 0:
            return None
        quantity = exposure_room / pending.limit_price
        if product is not None:
            bounded = clamp_spot_order(
                pending,
                quantity=quantity,
                product=product,
                minimum=minimum,
            )
            if isinstance(bounded, EntrySkipReason):
                return None
            quantity = bounded.quantity
    stress = costs.execution_stress
    if stress is not None:
        quantity *= Decimal(stress.entry_fill_fraction)
        if stress.max_entry_volume_fraction is not None:
            quantity = min(quantity, candle.volume * Decimal(stress.max_entry_volume_fraction))
    if product is not None:
        quantity = quantize_to_increment(quantity, product.base_increment)
        if quantity == 0:
            return None
    return pending if quantity == pending.quantity else replace(pending, quantity=quantity)


def _replacement(
    book: _Book,
    pending: _PendingEntry,
    candle: Candle,
    *,
    strategy: StrategyDefinition,
    costs: _Costs,
    cash: Decimal,
    exposure_room: Decimal | None,
) -> _PendingEntry | None:
    """Re-run normal sizing on the expiry close, preserving a parent position's protection."""
    record = book.records.get(candle.starts_at)
    if (
        record is None
        or _optional_indicator_value(record, strategy.exits.initial_stop.atr_indicator) is None
    ):
        return None
    if pending.is_pyramid_add != (book.position is not None):
        return None
    sized = _size_at_close(
        record,
        strategy=strategy,
        cash=cash,
        limit_price=candle.close,
        costs=costs,
        product=book.spot_product,
        position=book.position,
        exposure_room=exposure_room,
    )
    if isinstance(sized, EntrySkipReason):
        return None
    quantity = min(pending.quantity, sized.quantity)
    if book.spot_product is not None:
        bounded = clamp_spot_order(
            sized,
            quantity=quantity,
            product=book.spot_product,
            minimum=Decimal(strategy.sizing.min_quote_notional),
        )
        return None if isinstance(bounded, EntrySkipReason) else bounded
    if quantity * candle.close < Decimal(strategy.sizing.min_quote_notional):
        return None
    return replace(sized, quantity=quantity)


def _maybe_rest_entry(
    book: _Book,
    record: SignalTraceRecord,
    *,
    strategy: StrategyDefinition,
    costs: _Costs,
    cash: Decimal,
    limit_price: Decimal,
    may_open_book: bool,
    tally: _Tally,
    expiry_window: bool = False,
    exposure_room: Decimal | None = None,
) -> None:
    """Rest a post-only entry at the signal bar close when matched, off cooldown, and allowed.

    Every matched signal either rests an entry or is counted under exactly one skip
    reason, so a zero-trade result explains itself (ADR 0090). The checks are pure and
    decide exactly as before; only the counting is new. ``expiry_window`` is True when the
    fill bar would start at or after a dated contract's flatten time (ADR 0128).
    ``exposure_room`` is what remains of the document's shared strategy exposure budget
    (``_strategy_exposure_room``); None keeps the per-order ``cash`` fraction.
    """
    if record.entry_condition is EntryConditionOutcome.UNDEFINED:
        tally.warmup_bars += 1
        return
    if record.entry_condition is not EntryConditionOutcome.MATCHED:
        return
    tally.signals_matched += 1
    gate = _entry_gate(
        book,
        strategy=strategy,
        limit_price=limit_price,
        may_open_book=may_open_book,
        expiry_window=expiry_window,
    )
    if gate is not None:
        tally.skip(gate)
        return
    sized = _size_at_close(
        record,
        strategy=strategy,
        costs=costs,
        cash=cash,
        limit_price=limit_price,
        product=book.spot_product,
        position=book.position,
        exposure_room=exposure_room,
    )
    if isinstance(sized, EntrySkipReason):
        tally.skip(sized)
        return
    book.pending = sized
    tally.rested(sized)


def _size_at_close(
    record: SignalTraceRecord,
    *,
    strategy: StrategyDefinition,
    costs: _Costs,
    cash: Decimal,
    limit_price: Decimal,
    position: _Position | None,
    product: MarketProduct | None,
    exposure_room: Decimal | None,
) -> _PendingEntry | EntrySkipReason:
    """Use identical risk, fee, and protective-level checks for new and repriced entries."""
    if product is not None:
        return size_spot_order(
            record,
            strategy=strategy,
            product=product,
            position=position,
            limit_price=limit_price,
            cash=cash,
            fee=costs.maker_fee_rate,
            exposure_room=exposure_room,
        )
    return (
        _size_entry(
            record,
            strategy=strategy,
            cash=cash,
            limit_price=limit_price,
            maker_fee_rate=costs.maker_fee_rate,
            futures=costs.futures,
            exposure_room=exposure_room,
        )
        if position is None
        else _size_pyramid_add(
            record,
            strategy=strategy,
            cash=cash,
            limit_price=limit_price,
            maker_fee_rate=costs.maker_fee_rate,
            position=position,
            exposure_room=exposure_room,
        )
    )


def _entry_gate(
    book: _Book,
    *,
    strategy: StrategyDefinition,
    limit_price: Decimal,
    may_open_book: bool,
    expiry_window: bool = False,
) -> BacktestGateReason | None:
    """Name the book state that prevents resting an entry, or None when sizing may proceed.

    A position whose take-profit is working takes no add: paper rests the target at the
    fill-bar close and its ``PENDING_EXIT`` phase refuses adds, so an add could otherwise
    fill quantity the resting target never covered. Only a book without a target
    (``take_profit: {"kind": "none"}``) stays ``OPEN`` and may pyramid.
    """
    if expiry_window:
        return BacktestGateReason.EXPIRY_WINDOW
    if book.pending is not None:
        return BacktestGateReason.PENDING_ENTRY
    if book.cooldown_bars > 0:
        return BacktestGateReason.COOLDOWN
    position = book.position
    if position is None:
        return None if may_open_book else BacktestGateReason.MAX_POSITIONS
    if position.take_profit_resting and position.target_price is not None:
        return BacktestGateReason.IN_POSITION
    if can_pyramid_add(
        strategy=strategy,
        side=position.side,
        entry_price=Decimal(position.entry.price),
        mark=limit_price,
        add_count=position.add_count,
    ):
        return None
    return BacktestGateReason.IN_POSITION


def _bounded_notional(
    strategy: StrategyDefinition,
    *,
    cash: Decimal,
    stop_distance: Decimal,
    limit_price: Decimal,
    maker_fee_rate: Decimal,
    exposure_room: Decimal | None = None,
) -> _SizedNotional | EntrySkipReason:
    """Return ATR-risk notional bounded by strategy, exposure, and cash limits, if tradable.

    The cash bound keeps ``_CASH_CAP_HEADROOM`` back from ``cash / (1 + maker fee)``. The
    fill re-derives notional from ``quantity = notional / price``, so sizing to exactly
    that bound left funding to last-digit rounding, and about a third of cash-capped
    entries were refused at fill. Live sizing rounds down to venue increments for the same
    reason. ``exposure_room`` replaces the per-order exposure bound with what is left of
    the document's shared budget.
    """
    risk_quantity = cash * Decimal(strategy.sizing.risk_fraction) / stop_distance
    maximum_notional = min(
        Decimal(strategy.sizing.max_quote_notional),
        (
            cash * Decimal(strategy.portfolio_limits.max_strategy_exposure_fraction)
            if exposure_room is None
            else exposure_room
        ),
        cash / (Decimal("1") + maker_fee_rate) * (Decimal("1") - _CASH_CAP_HEADROOM),
    )
    requested = risk_quantity * limit_price
    notional = min(requested, maximum_notional)
    if notional < Decimal(strategy.sizing.min_quote_notional):
        return EntrySkipReason.NOTIONAL_BELOW_MINIMUM
    return _SizedNotional(notional=notional, capped=requested > maximum_notional)


def _size_entry(
    signal: SignalTraceRecord,
    *,
    strategy: StrategyDefinition,
    cash: Decimal,
    limit_price: Decimal,
    maker_fee_rate: Decimal,
    futures: _FuturesTerms | None = None,
    exposure_room: Decimal | None = None,
) -> _PendingEntry | EntrySkipReason:
    """Size a resting entry at the signal close using ATR risk, without filling yet.

    Geometry is the shared ``entry_levels`` that paper and live use (without venue
    increments): a short whose target would be at or below zero is ``target_not_positive``.
    A futures entry is whole contracts within the leverage, buffer, and margin bounds.
    ``exposure_room`` bounds a spot notional by the document's remaining shared exposure
    budget (``_strategy_exposure_room``); None keeps the per-order fraction of ``cash``.
    Futures books are single-product, never pyramid, and bound exposure on margin, so
    their contract sizing ignores it.
    """
    atr = _indicator_value(signal, strategy.exits.initial_stop.atr_indicator)
    stop_distance = atr * Decimal(strategy.exits.initial_stop.multiple)
    side: PositionSide = strategy.entry.side
    levels = entry_levels(
        side=RuntimePositionSide(side),
        entry_price=limit_price,
        stop_distance=stop_distance,
        reward_multiple=reward_risk_multiple(strategy.exits),
    )
    if isinstance(levels, EntrySkipReason):
        return levels
    if not target_guard_allows(
        strategy.entry.economic_guard,
        side=side,
        entry=limit_price,
        target=levels.target_price,
        fee=maker_fee_rate,
        fee_per_unit=Decimal(0) if futures is None else futures.fee_per_unit(),
    ):
        return EntrySkipReason.NET_TARGET_BELOW_MINIMUM
    if futures is not None:
        contracts = _size_contracts(
            futures,
            strategy,
            cash=cash,
            side=side,
            limit_price=limit_price,
            requested_notional=cash
            * Decimal(strategy.sizing.risk_fraction)
            / stop_distance
            * limit_price,
            maker_fee_rate=maker_fee_rate,
        )
        if isinstance(contracts, EntrySkipReason):
            return contracts
        quantity, capped = contracts
    else:
        sized = _bounded_notional(
            strategy,
            cash=cash,
            stop_distance=stop_distance,
            limit_price=limit_price,
            maker_fee_rate=maker_fee_rate,
            exposure_room=exposure_room,
        )
        if isinstance(sized, EntrySkipReason):
            return sized
        quantity, capped = sized.notional / limit_price, sized.capped
    return _PendingEntry(
        signal=signal,
        limit_price=limit_price,
        quantity=quantity,
        stop_price=levels.stop_price,
        target_price=levels.target_price,
        waited_bars=0,
        maker_fee_rate=maker_fee_rate,
        side=side,
        size_capped=capped,
    )


def _size_pyramid_add(
    signal: SignalTraceRecord,
    *,
    strategy: StrategyDefinition,
    cash: Decimal,
    limit_price: Decimal,
    maker_fee_rate: Decimal,
    position: _Position,
    exposure_room: Decimal | None = None,
) -> _PendingEntry | EntrySkipReason:
    """Size a same-side add against the existing stop without worsening the target.

    The add copies the open position's stop and target; ``exposure_room`` already counts
    the open inventory, so the add only spends what is left of the shared budget.
    """
    if not target_guard_allows(
        strategy.entry.economic_guard,
        side=position.side,
        entry=limit_price,
        target=position.target_price,
        fee=maker_fee_rate,
    ):
        return EntrySkipReason.NET_TARGET_BELOW_MINIMUM
    stop_distance = (
        limit_price - position.stop_price
        if position.side == "long"
        else position.stop_price - limit_price
    )
    if limit_price <= 0:
        return EntrySkipReason.ENTRY_PRICE_NOT_POSITIVE
    if stop_distance <= 0:
        return EntrySkipReason.STOP_DISTANCE_NOT_POSITIVE
    if cash <= 0:
        return EntrySkipReason.INSUFFICIENT_CASH
    sized = _bounded_notional(
        strategy,
        cash=cash,
        stop_distance=stop_distance,
        limit_price=limit_price,
        maker_fee_rate=maker_fee_rate,
        exposure_room=exposure_room,
    )
    if isinstance(sized, EntrySkipReason):
        return sized
    return _PendingEntry(
        signal=signal,
        limit_price=limit_price,
        quantity=sized.notional / limit_price,
        stop_price=position.stop_price,
        target_price=position.target_price,
        waited_bars=0,
        maker_fee_rate=maker_fee_rate,
        side=position.side,
        is_pyramid_add=True,
        size_capped=sized.capped,
    )


def _strategy_exposure_room(
    books: Iterable[_Book],
    *,
    strategy: StrategyDefinition,
    cash: Decimal,
    replacing: _Book | None = None,
) -> Decimal:
    """What is left of a spot document's one strategy exposure budget; may be negative.

    The budget is ``max_strategy_exposure_fraction`` of the strategy's capital at cost:
    free cash plus long inventory, less short proceeds already in cash. Open inventory at
    cost, adds included, and every working entry or add at its limit count against it,
    on every product book.
    """
    capital = cash
    committed = Decimal(0)
    for book in books:
        position = book.position
        if position is not None:
            notional = Decimal(position.entry.notional)
            committed += notional
            capital += -notional if position.side == "short" else notional
        pending = book.pending
        if pending is not None and book is not replacing:
            committed += pending.quantity * pending.limit_price
    return capital * Decimal(strategy.portfolio_limits.max_strategy_exposure_fraction) - committed
