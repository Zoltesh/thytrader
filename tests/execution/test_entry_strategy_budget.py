"""Paper and live size against the same shared strategy budget as the backtest kernel.

``max_strategy_exposure_fraction`` bounds the document's open inventory at cost plus every
working entry or add on any product, not each order on its own.
"""

from __future__ import annotations

from decimal import Decimal
from typing import TYPE_CHECKING
from unittest.mock import AsyncMock

import pytest

from tests.backtest.test_kernel import _SIGNAL, _WARMUP, _bars, _run, _with
from tests.execution.test_pyramid_parity import _OPEN, _adding, _liquid, paper_run
from tests.execution.test_same_bar_exit_parity import _product
from thytrader.backtest.kernel import simulate_backtest
from thytrader.execution.entry_sizing import (
    _sizing_snapshot,
    _strategy_exposure_room,
    _within_strategy_budget,
)
from thytrader.trading.geometry import EntrySkipReason
from thytrader.trading.models import OrderSide, OrderStatus
from thytrader.trading.overlay import overlay_snapshot
from thytrader.trading.sizing import SizedEntry

if TYPE_CHECKING:
    from thytrader.strategies.models import StrategyDefinition

pytestmark = pytest.mark.anyio


def _budgeted(fraction: str) -> StrategyDefinition:
    """An untargeted two-lot pyramiding book with one strategy exposure fraction."""
    return _with(
        _adding(target=False),
        portfolio_limits={
            "max_strategy_exposure_fraction": fraction,
            "max_concurrent_positions": 1,
        },
    )


async def test_working_add_and_inventory_count_against_the_room() -> None:
    """After the first lot fills and an add rests, both are already committed."""
    strategy = _budgeted("0.05")
    bars = _liquid(_bars(*_WARMUP, _SIGNAL, _OPEN))
    snapshot = await paper_run(strategy, bars)
    position = snapshot.position
    assert position is not None
    (add,) = [
        order
        for order in snapshot.orders
        if order.side is OrderSide.BUY and order.status is OrderStatus.OPEN
    ]
    assert add.price is not None
    cash = snapshot.deployment.cash
    inventory = position.quantity * position.entry_price
    room = _strategy_exposure_room(snapshot, strategy=strategy, sizing_cash=cash)
    expected = (cash + inventory) * Decimal("0.05") - inventory - add.quantity * add.price
    assert room == expected


async def test_paper_add_is_trimmed_to_the_room_the_inventory_left_like_the_kernel() -> None:
    """At 3% the first lot (about 233) leaves about 67 of the 300 budget for the add."""
    strategy = _budgeted("0.03")
    bars = _liquid(
        _bars(*_WARMUP, _SIGNAL, _OPEN, ("16", "17", "14.5", "16"), ("16", "17", "14", "16"))
    )
    paper = await paper_run(strategy, bars[:-1])
    assert paper.position is not None and paper.position.add_count == 2
    paper_notional = paper.position.quantity * paper.position.entry_price
    assert paper_notional <= Decimal("300")
    (trade,) = simulate_backtest(_run(strategy, evaluation_hours=3), strategy, bars).trades
    assert abs(Decimal(trade.entry.quantity) - paper.position.quantity) <= Decimal("2e-8")


async def test_product_overlay_counts_another_products_open_order() -> None:
    """A focused ETH book must see quote reserved by a still unfilled BTC entry."""
    strategy = _budgeted("0.01")
    snapshot = await paper_run(strategy, _liquid(_bars(*_WARMUP, _SIGNAL)))
    overlay = overlay_snapshot(snapshot, "ETH-USD")
    assert not overlay.orders and len(snapshot.orders) == 1
    store = AsyncMock()
    store.get_accounting_snapshot.return_value = snapshot
    sizing = await _sizing_snapshot(overlay, store)
    store.get_accounting_snapshot.assert_awaited_once_with(snapshot.deployment.id)
    assert sizing.position is None
    room = _strategy_exposure_room(sizing, strategy=strategy, sizing_cash=snapshot.deployment.cash)
    assert 0 <= room < Decimal("0.01")


def _sized(quantity: str, price: str = "10") -> SizedEntry:
    """Build a legal round-number order before the document budget applies."""
    return SizedEntry(
        quantity=Decimal(quantity),
        notional=Decimal(quantity) * Decimal(price),
        entry_price=Decimal(price),
        stop_price=Decimal(8),
        target_price=None,
    )


def test_an_order_within_the_room_is_unchanged() -> None:
    """An order the shared budget can still hold is returned as sized."""
    sized = _sized("5")
    assert (
        _within_strategy_budget(
            sized, room=Decimal(50), strategy=_budgeted("1"), product=_product()
        )
        is sized
    )


def test_an_order_over_the_room_rounds_down_to_the_increment() -> None:
    """The quantity rounds down to the base increment and keeps the protective levels."""
    trimmed = _within_strategy_budget(
        _sized("5"), room=Decimal("33.333333339"), strategy=_budgeted("1"), product=_product()
    )
    assert isinstance(trimmed, SizedEntry)
    assert trimmed.quantity == Decimal("3.33333333")
    assert trimmed.notional == Decimal("33.3333333")
    assert trimmed.stop_price == Decimal(8)


def test_a_spent_budget_skips_below_the_minimum_notional() -> None:
    """A budget already overcommitted elsewhere leaves nothing to rest."""
    assert (
        _within_strategy_budget(
            _sized("5"), room=Decimal("-1"), strategy=_budgeted("1"), product=_product()
        )
        is EntrySkipReason.NOTIONAL_BELOW_MINIMUM
    )
