"""Pyramid adds follow paper: no add while a target works, no stale add after an exit.

Paper rests the take-profit at the fill-bar close and its ``PENDING_EXIT`` phase refuses
adds, so only a book without a target stays ``OPEN`` and may add. A working add belongs
to its position: paper cancels it when the position exits, and the simulation must not
let it reopen the book later (during cooldown or otherwise) nor let a resting target sell
quantity it never covered.
"""

from __future__ import annotations

from dataclasses import replace
from decimal import Decimal
from typing import TYPE_CHECKING

import pytest

from tests.backtest.test_kernel import _SIGNAL, _WARMUP, _bars, _run, _strategy, _with
from tests.execution.test_same_bar_exit_parity import _product
from thytrader.backtest.kernel import simulate_backtest, simulate_backtest_with_diagnostics
from thytrader.backtest.models import BacktestGateReason
from thytrader.execution.loop import process_closed_bar
from thytrader.execution.paper import PaperBroker
from thytrader.risk.models import compiled_default_risk_policy
from thytrader.strategies.models import strategy_fingerprint
from thytrader.trading.entry_latch import entry_inhibition_scope
from thytrader.trading.ids import utc_now, uuid7
from thytrader.trading.memory import InMemoryExecutionStore
from thytrader.trading.models import (
    Deployment,
    DeploymentMode,
    DeploymentStatus,
    OrderSide,
    OrderStatus,
    RuntimePhase,
)

if TYPE_CHECKING:
    from thytrader.market_data.models import Candle
    from thytrader.strategies.models import StrategyDefinition
    from thytrader.trading.models import DeploymentSnapshot

pytestmark = pytest.mark.anyio

# Entry rests at 14 on the signal close and fills on _OPEN, whose close (15) is above
# the entry, so the rule matches again and an add may rest at 15.
_OPEN = ("14", "15", "13.5", "15")
_END = ("17", "18", "16", "17")


def _liquid(bars: tuple[Candle, ...]) -> tuple[Candle, ...]:
    """Ample volume so no fill-size limit explains a result."""
    return tuple(replace(bar, volume=Decimal("10000")) for bar in bars)


def _adding(*, target: bool = True, **exits: object) -> StrategyDefinition:
    """Two-lot pyramiding with a five-bar cooldown; ``target=False`` rests no take-profit."""
    base = _strategy()
    exit_rules = base.exits.model_dump(mode="python")
    if not target:
        exit_rules["take_profit"] = {"kind": "none"}
    exit_rules.update(exits)
    return _with(
        base,
        entry={
            **base.entry.model_dump(mode="python"),
            "max_open_positions": 2,
            "pyramiding": {"enabled": True},
            "cooldown_bars": 5,
        },
        exits=exit_rules,
        execution={
            **base.execution.model_dump(mode="python"),
            "max_entry_wait_bars": 3,
            "on_unfilled_entry": "cancel",
        },
    )


async def paper_run(
    strategy: StrategyDefinition, bars: tuple[Candle, ...], *, cash: str = "10000"
) -> DeploymentSnapshot:
    """Process the bars after warmup through the in-memory paper loop."""
    store = InMemoryExecutionStore()
    now = utc_now()
    deployment = Deployment(
        id=uuid7(now),
        strategy_fingerprint=strategy_fingerprint(strategy),
        strategy_id=strategy.strategy_id,
        product_id="BTC-USD",
        mode=DeploymentMode.PAPER,
        status=DeploymentStatus.RUNNING,
        paper_starting_cash=Decimal(cash),
        paper_maker_fee_rate=Decimal("0.001"),
        paper_taker_fee_rate=Decimal("0.002"),
        cash=Decimal(cash),
        phase=RuntimePhase.FLAT,
        created_at=now,
        updated_at=now,
        timeframe="1h",
    )
    await store.create_deployment(deployment)
    snapshot = await store.get_deployment(deployment.id)
    policy = compiled_default_risk_policy().model_copy(
        update={"allow_intra_strategy_pyramiding": True}
    )
    with entry_inhibition_scope(DeploymentMode.PAPER, inhibited=False):
        for index in range(len(_WARMUP), len(bars)):
            snapshot = await process_closed_bar(
                snapshot,
                strategy=strategy,
                product=_product(),
                candles=bars[: index + 1],
                broker=PaperBroker(),
                store=store,
                risk_policy=policy,
            )
    return snapshot


def _buy_orders(snapshot: DeploymentSnapshot) -> list[OrderStatus]:
    """List entry-side order states in submission order."""
    return [order.status for order in snapshot.orders if order.side is OrderSide.BUY]


async def test_a_working_target_blocks_the_add_in_both_modes() -> None:
    """Paper rests the target at the fill-bar close, so neither mode rests an add."""
    strategy = _adding()
    bars = _liquid(_bars(*_WARMUP, _SIGNAL, _OPEN, ("15", "16", "14.5", "16"), _END))
    paper = await paper_run(strategy, bars[:4])
    assert paper.deployment.phase is RuntimePhase.PENDING_EXIT
    assert _buy_orders(paper) == [OrderStatus.FILLED]
    result, diagnostics = simulate_backtest_with_diagnostics(
        _run(strategy, evaluation_hours=3), strategy, bars
    )
    assert diagnostics.entries_rested == 1
    gated = {item.reason: item.count for item in diagnostics.skipped}
    assert gated[BacktestGateReason.IN_POSITION] >= 1
    (trade,) = result.trades
    assert Decimal(trade.entry.price) == Decimal("14")


async def test_a_resting_add_cannot_reopen_the_book_during_cooldown() -> None:
    """The original position exits on its target; no later bar opens a second trade."""
    strategy = _adding()
    bars = _liquid(
        _bars(*_WARMUP, _SIGNAL, _OPEN, ("16", "28", "16", "27"), ("16", "17", "14", "16"), _END)
    )
    result = simulate_backtest(_run(strategy, evaluation_hours=4), strategy, bars)
    paper = await paper_run(strategy, bars[:-1])
    assert paper.position is None and paper.deployment.cooldown_bars_remaining == 4
    assert [trade.exit.reason for trade in result.trades] == ["take_profit"]
    assert result.trades[0].exit.candle_starts_at == bars[4].starts_at


async def test_a_target_never_sells_quantity_it_did_not_cover() -> None:
    """An add and the target touching one bar: only the covered quantity can exit."""
    strategy = _adding()
    bars = _liquid(
        _bars(*_WARMUP, _SIGNAL, _OPEN, ("16", "28", "14", "27"), ("16", "17", "14", "16"), _END)
    )
    before = await paper_run(strategy, bars[:4])
    assert before.position is not None
    covered = before.position.quantity
    result = simulate_backtest(_run(strategy, evaluation_hours=4), strategy, bars)
    exited = sum(
        Decimal(trade.exit.quantity)
        for trade in result.trades
        if trade.exit.candle_starts_at == bars[4].starts_at and trade.exit.reason == "take_profit"
    )
    assert 0 < exited <= covered + _product().base_increment


async def test_an_untargeted_add_is_cancelled_with_its_position() -> None:
    """A time exit closes the book while the add still works below; paper cancels it."""
    strategy = _adding(target=False, time_exit={"max_bars_held": 1})
    bars = _liquid(
        _bars(*_WARMUP, _SIGNAL, _OPEN, ("16", "17", "15.5", "16"), ("16", "16", "14", "15"), _END)
    )
    paper = await paper_run(strategy, bars[:-1])
    assert paper.position is None
    assert _buy_orders(paper) == [OrderStatus.FILLED, OrderStatus.CANCELED]
    result, diagnostics = simulate_backtest_with_diagnostics(
        _run(strategy, evaluation_hours=4), strategy, bars
    )
    assert [trade.exit.reason for trade in result.trades] == ["time_exit"]
    assert diagnostics.entries_rested == 2
    assert diagnostics.entries_filled == 1
    assert diagnostics.entries_expired == 1


async def test_an_untargeted_add_fills_and_scales_the_book_like_paper() -> None:
    """Without a target the add rests, fills, and averages in identically in both modes."""
    strategy = _adding(target=False)
    bars = _liquid(
        _bars(*_WARMUP, _SIGNAL, _OPEN, ("16", "17", "14.5", "16"), ("16", "17", "14", "16"), _END)
    )
    paper = await paper_run(strategy, bars[:-1])
    assert paper.position is not None and paper.position.add_count == 2
    (trade,) = simulate_backtest(_run(strategy, evaluation_hours=4), strategy, bars).trades
    assert abs(Decimal(trade.entry.quantity) - paper.position.quantity) <= Decimal("1e-7")
    assert trade.exit.reason == "evaluation_end"
