"""``max_strategy_exposure_fraction`` is one budget for the whole spot document.

Open inventory at cost (adds included) and every working entry or add count against it
on every product book, so simultaneous BTC and ETH entries share it rather than each
spending the full fraction.
"""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from typing import TYPE_CHECKING, cast

from tests.backtest.test_kernel import (
    _SIGNAL,
    _WARMUP,
    _bars,
    _doubled,
    _multi_instrument_strategy,
    _run,
    _with,
)
from tests.execution.test_pyramid_parity import _OPEN, _adding, _liquid
from thytrader.backtest.kernel import simulate_backtest, simulate_backtest_with_diagnostics
from thytrader.backtest.kernel_entries import _strategy_exposure_room
from thytrader.backtest.kernel_state import _Book, _PendingEntry, _Position
from thytrader.backtest.models import BacktestFill
from thytrader.trading.geometry import EntrySkipReason

if TYPE_CHECKING:
    from thytrader.evaluation.trace import SignalTraceRecord
    from thytrader.strategies.models import StrategyDefinition

_FLAT = ("14", "15", "13", "14")


def _two_products(fraction: str) -> StrategyDefinition:
    """Allow two markets to compete for the same spot exposure budget."""
    return _with(
        _multi_instrument_strategy(),
        portfolio_limits={
            "max_strategy_exposure_fraction": fraction,
            "max_concurrent_positions": 2,
        },
    )


def _entry_notional_by_product(fraction: str) -> tuple[Decimal, Decimal, Decimal]:
    """Return the two simultaneous commitments and their initial capital."""
    strategy = _two_products(fraction)
    bars = _liquid(_bars(*_WARMUP, _SIGNAL, *((_FLAT,) * 5)))
    result = simulate_backtest(
        _run(strategy, evaluation_hours=5),
        strategy,
        bars,
        additional_instrument_candles={"ETH-USD": _doubled(bars)},
    )
    # Every trade stays open to the evaluation end, so all entries are held together.
    assert all(t.exit.reason == "evaluation_end" for t in result.trades)
    btc = sum((Decimal(t.entry.notional) for t in result.trades if Decimal(t.entry.price) < 20), 0)
    eth = sum((Decimal(t.entry.notional) for t in result.trades if Decimal(t.entry.price) > 20), 0)
    return Decimal(btc), Decimal(eth), Decimal(result.summary.initial_equity)


def test_simultaneous_products_share_one_strategy_budget() -> None:
    """At 1% of 10,000 the first product takes the whole 100; the second gets nothing."""
    btc, eth, equity = _entry_notional_by_product("0.01")
    assert btc + eth <= equity * Decimal("0.01")
    assert btc == Decimal("100")
    assert eth == 0


def test_a_working_entry_leaves_only_the_remainder_to_another_product() -> None:
    """At 4% the BTC entry (about 233) rests first; ETH gets at most the remaining 167."""
    btc, eth, equity = _entry_notional_by_product("0.04")
    budget = equity * Decimal("0.04")
    assert Decimal("233") < btc < Decimal("234")
    assert Decimal("166") < eth
    assert btc + eth <= budget


def test_a_budget_spent_elsewhere_skips_below_the_minimum_notional() -> None:
    """The product sized second finds no room and names the minimum-notional skip."""
    strategy = _two_products("0.01")
    bars = _liquid(_bars(*_WARMUP, _SIGNAL, *((_FLAT,) * 5)))
    _result, diagnostics = simulate_backtest_with_diagnostics(
        _run(strategy, evaluation_hours=5),
        strategy,
        bars,
        additional_instrument_candles={"ETH-USD": _doubled(bars)},
    )
    skipped = {item.reason: item.count for item in diagnostics.skipped}
    assert skipped[EntrySkipReason.NOTIONAL_BELOW_MINIMUM] >= 1


def test_an_add_spends_only_what_the_open_inventory_left() -> None:
    """At 3% the first lot (about 233) leaves about 67 of the 300 budget for the add."""
    strategy = _with(
        _adding(target=False),
        portfolio_limits={"max_strategy_exposure_fraction": "0.03", "max_concurrent_positions": 1},
    )
    bars = _liquid(
        _bars(*_WARMUP, _SIGNAL, _OPEN, ("16", "17", "14.5", "16"), ("16", "17", "14", "16"))
    )
    (trade,) = simulate_backtest(_run(strategy, evaluation_hours=3), strategy, bars).trades
    assert Decimal(trade.entry.notional) <= Decimal("300")
    added = Decimal(trade.entry.quantity) - Decimal(100) / Decimal(6)
    assert Decimal("4.44") < added < Decimal("4.45")


def _fill(notional: str, price: str) -> BacktestFill:
    """Construct a fee-free fill at a known notional."""
    return BacktestFill(
        candle_starts_at=datetime(2026, 8, 1, tzinfo=UTC),
        price=price,
        quantity=str(Decimal(notional) / Decimal(price)),
        notional=notional,
        fee="0",
        fee_rate="0",
    )


def test_room_counts_inventory_and_working_orders_on_every_book() -> None:
    """Capital is cash plus long cost less short proceeds; both legs and orders commit."""
    long_book = _Book(product_id="BTC-USD", candle_by_start={}, records={})
    long_book.position = _Position(
        entry=_fill("200", "10"), stop_price=Decimal(8), target_price=None, entered_bar_index=0
    )
    short_book = _Book(product_id="ETH-USD", candle_by_start={}, records={})
    short_book.position = _Position(
        entry=_fill("100", "20"),
        stop_price=Decimal(22),
        target_price=None,
        entered_bar_index=0,
        side="short",
    )
    working = _Book(product_id="SOL-USD", candle_by_start={}, records={})
    working.pending = _PendingEntry(
        signal=cast("SignalTraceRecord", None),
        limit_price=Decimal(5),
        quantity=Decimal(10),
        stop_price=Decimal(4),
        target_price=None,
        waited_bars=0,
    )
    strategy = _two_products("0.5")
    room = _strategy_exposure_room(
        (long_book, short_book, working), strategy=strategy, cash=Decimal(1000)
    )
    # capital 1000 + 200 - 100 = 1100; budget 550; committed 200 + 100 + 50 = 350.
    assert room == Decimal(200)
