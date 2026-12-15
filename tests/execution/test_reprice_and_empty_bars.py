"""Paper and simulated maker orders require traded volume and obey replacement limits."""

from __future__ import annotations

from decimal import Decimal
from typing import TYPE_CHECKING

import pytest

from tests.backtest import test_kernel_futures as futures
from tests.backtest.test_kernel import (
    _SIGNAL,
    _WARMUP,
    _bars,
    _run,
    _short_strategy,
    _strategy,
    _with,
)
from tests.execution.test_pyramid_parity import _liquid, paper_run
from thytrader.backtest.kernel import simulate_backtest, simulate_backtest_with_diagnostics
from thytrader.backtest.models import backtest_result_fingerprint
from thytrader.backtest.projections import BacktestProjection
from thytrader.market_data.no_trade import no_trade_bar
from thytrader.research.campaigns import CampaignCaseStatus, ValidationGates, validation_status

if TYPE_CHECKING:
    from thytrader.market_data.models import Candle

_END = ("17", "18", "16", "17")


def _quiet_intervals(count: int) -> tuple[Candle, ...]:
    """Each cycle has a signal, a no-trade interval at the signal close, then a higher low."""
    cycle = (_SIGNAL, ("14", "14", "14", "14"), ("15", "16", "15", "15"))
    bars = list(_liquid(_bars(*_WARMUP, *(cycle * count), _END)))
    for index in range(len(_WARMUP) + 1, len(bars), len(cycle)):
        bars[index] = no_trade_bar(bars[index].starts_at, bars[index - 1].close)
    return tuple(bars)


@pytest.mark.anyio
async def test_same_repriced_buy_is_capped_and_stops_in_both_modes() -> None:
    """Identical signals, fees, and candles. The order moves from 14 to 17."""
    base = _strategy()
    strategy = _with(
        base,
        entry={**base.entry.model_dump(), "cooldown_bars": 4},
        sizing={**base.sizing.model_dump(), "max_quote_notional": "200"},
        execution={
            **base.execution.model_dump(),
            "max_entry_wait_bars": 1,
            "on_unfilled_entry": "reprice",
        },
    )
    bars = _liquid(
        _bars(
            *_WARMUP,
            _SIGNAL,
            ("15", "18", "15", "17"),
            ("17", "18", "16", "17"),
            ("17", "27", "16", "17"),
            ("17", "18", "9", "10"),
            ("10", "11", "9", "10"),
        )
    )
    run = _run(strategy, evaluation_hours=5, slippage_bps="0")
    result = simulate_backtest(run, strategy, bars)
    paper = await paper_run(strategy, bars[:-1])
    (trade,) = result.trades
    assert trade.entry.price == "17"
    assert trade.exit.price == "10"
    assert trade.exit.reason == "stop_loss"
    assert Decimal(trade.entry.notional) <= 200
    assert paper.position is None
    assert len(paper.fills) == 2
    assert all(
        order.quantity * order.price <= 200
        for order in paper.orders
        if order.side.value == "buy" and order.price is not None
    )
    actual = paper.deployment.cash - Decimal(10000)
    assert abs(Decimal(trade.net_pnl) - actual) < Decimal("0.01")


def test_no_trade_intervals_cannot_supply_the_entire_passing_sample() -> None:
    """A result based solely on impossible maker entries must not qualify."""
    base = _strategy()
    strategy = _with(
        base,
        entry={**base.entry.model_dump(), "cooldown_bars": 1},
        exits={**base.exits.model_dump(), "time_exit": {"max_bars_held": 1}},
        execution={
            **base.execution.model_dump(),
            "max_entry_wait_bars": 1,
            "on_unfilled_entry": "cancel",
        },
    )
    candles = _quiet_intervals(10)
    spec = _run(strategy, evaluation_hours=30)
    result, diagnostics = simulate_backtest_with_diagnostics(spec, strategy, candles)
    # Only the first order waits. Subsequent buys fill on real pullbacks.
    assert diagnostics.no_trade_entries_waited == 1
    assert result.summary.trade_count == 9
    quiet = {bar.starts_at for bar in candles if bar.volume == 0}
    projection = BacktestProjection(
        result_fingerprint=backtest_result_fingerprint(result),
        run_fingerprint=result.run_fingerprint,
        strategy_fingerprint=result.strategy_fingerprint,
        dataset_fingerprint=result.dataset_fingerprint,
        summary=result.summary,
        costs=spec.costs,
    )
    status = validation_status(projection, ValidationGates())
    fictitious = sum(t.entry.candle_starts_at in quiet for t in result.trades)
    assert fictitious == 0, (
        f"{fictitious} of {len(result.trades)} entries on zero volume, "
        f"net {Decimal(result.summary.total_net_pnl):.2f}, gate {status.value}"
    )
    assert status == CampaignCaseStatus.INSUFFICIENT_SAMPLE


@pytest.mark.anyio
async def test_paper_limit_waits_on_an_empty_interval() -> None:
    """The previous close on a flat no-trade bar provides a mark, not a fill."""
    bars = _quiet_intervals(1)[:4]
    paper = await paper_run(_strategy(), bars)
    assert bars[-1].volume == 0
    assert not paper.fills, "A maker buy filled on the synthetic bar at the previous close"


def test_net_target_guard_includes_both_fixed_contract_fees() -> None:
    """A target already below the guard after fixed fees must block the entry."""
    base = futures._strategy(stop_multiple="0.5")
    floor = "0.005"
    strategy = _with(
        base,
        entry={
            **base.entry.model_dump(),
            "economic_guard": {"minimum_net_target_return_fraction": floor},
        },
    )
    # ATR 0.18 gives a 0.09 stop distance and a 0.18 target move. Fixed costs
    # alone are 0.01 per contract of 0.1 units on each leg, or 0.20 per unit.
    bars = futures._bars(
        *(("14", "14.09", "13.91", "14"),) * 3,
        ("14", "14.05", "13.99", "14.01"),
        ("14.01", "14.2", "14", "14.19"),
        ("14", "14", "14", "14"),
    )
    spec = futures._spec(strategy, hours=3, funding={"constant_rate": "0"})
    assert spec.costs.fee_per_contract == "0.01"
    result = simulate_backtest(spec, strategy, _liquid(bars))
    for trade in result.trades:
        if trade.exit.reason == "take_profit":
            realized = Decimal(trade.net_pnl) / Decimal(trade.entry.notional)
            assert realized >= Decimal(floor), (
                f"Target hit with zero funding and {realized:.3%} net despite a 0.50% floor"
            )
    assert not result.trades, "The known round-trip contract costs exceed the entire target"


@pytest.mark.anyio
@pytest.mark.parametrize("short", [False, True])
async def test_waiting_limit_can_fill_after_a_no_trade_bar(*, short: bool) -> None:
    """An unexpired buy or sell waits for traded volume in paper and backtest."""
    base = _short_strategy() if short else _strategy()
    strategy = _with(base, execution={**base.execution.model_dump(), "max_entry_wait_bars": 3})
    bars = list(_liquid(_bars(*_WARMUP, _SIGNAL, _SIGNAL, _SIGNAL, _END)))
    bars[3] = no_trade_bar(bars[3].starts_at, bars[2].close)
    result, diagnostics = simulate_backtest_with_diagnostics(
        _run(strategy, evaluation_hours=3), strategy, tuple(bars)
    )
    assert diagnostics.no_trade_entries_waited == 1
    assert result.trades[0].entry.candle_starts_at == bars[4].starts_at
    assert not (await paper_run(strategy, tuple(bars[:4]))).fills
    paper = await paper_run(strategy, tuple(bars[:5]))
    assert len(paper.fills) == 1


@pytest.mark.anyio
async def test_repriced_short_uses_a_fresh_stop_and_target() -> None:
    """A falling sell limit must resize at its new ATR and stop at the closer level."""
    base = _short_strategy()
    strategy = _with(
        base,
        execution={
            **base.execution.model_dump(),
            "max_entry_wait_bars": 1,
            "on_unfilled_entry": "reprice",
        },
        entry={**base.entry.model_dump(), "cooldown_bars": 4},
    )
    bars = _liquid(
        _bars(
            *_WARMUP,
            _SIGNAL,
            ("13", "13", "12", "12"),
            ("12", "13", "11", "12"),
            ("12", "18", "11", "17"),
            _END,
        )
    )
    result = simulate_backtest(_run(strategy, evaluation_hours=4, slippage_bps="0"), strategy, bars)
    paper = await paper_run(strategy, bars[:-1])
    (trade,) = result.trades
    assert trade.entry.price == "12"
    assert trade.exit.reason == "stop_loss"
    assert Decimal(trade.exit.price) < 20
    assert paper.position is None
    assert len(paper.fills) == 2
    assert abs(Decimal(trade.net_pnl) - (paper.deployment.cash - 10000)) < Decimal("0.01")


@pytest.mark.anyio
async def test_a_quiet_interval_at_the_resting_target_waits_for_actual_volume() -> None:
    """A fill bar can close at the target without a subsequent zero-volume sale."""
    bars = list(
        _liquid(
            _bars(
                *_WARMUP,
                _SIGNAL,
                ("14", "27", "13", "26"),
                ("26", "26", "26", "26"),
                ("26", "27", "25", "26"),
                ("26", "27", "25", "26"),
            )
        )
    )
    bars[4] = no_trade_bar(bars[4].starts_at, bars[3].close)
    strategy = _strategy()
    result = simulate_backtest(_run(strategy, evaluation_hours=4), strategy, tuple(bars))
    (trade,) = result.trades
    assert trade.exit.reason == "take_profit"
    assert trade.exit.candle_starts_at == bars[5].starts_at
    assert len((await paper_run(strategy, tuple(bars[:5]))).fills) == 1
    assert len((await paper_run(strategy, tuple(bars[:6]))).fills) == 2
