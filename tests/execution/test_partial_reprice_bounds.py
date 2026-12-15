"""A spot remainder repriced beside its own partial fill never adds risk at the retained stop."""

from __future__ import annotations

from dataclasses import replace
from datetime import timedelta
from decimal import Decimal
from typing import TYPE_CHECKING
from uuid import uuid4

import pytest

from tests.execution.test_loop import _always_entry_strategy, _candles, _product, _running_snapshot
from tests.execution.test_order_lifecycle_regressions import _RacingPaper
from thytrader.execution import entry_reprice
from thytrader.execution.decision_scope import decision_observation_scope
from thytrader.execution.leases import RevisionFencedStore
from thytrader.execution.loop import process_closed_bar
from thytrader.market_data.models import Candle
from thytrader.risk.models import compiled_default_risk_policy
from thytrader.trading.geometry import EntrySkipReason
from thytrader.trading.ids import utc_now
from thytrader.trading.memory import InMemoryExecutionStore
from thytrader.trading.models import (
    DeploymentSnapshot,
    DeploymentStatus,
    IntentPurpose,
    Order,
    OrderIntent,
    OrderKind,
    OrderSide,
    OrderStatus,
    Position,
    PositionSide,
)

if TYPE_CHECKING:
    from thytrader.market_data.models import MarketProduct
    from thytrader.strategies.models import StrategyDefinition

pytestmark = pytest.mark.anyio


class _Book:
    """One always-entering paper book driven bar by bar above its resting entry."""

    def __init__(
        self,
        *,
        store: InMemoryExecutionStore,
        strategy: StrategyDefinition,
        snapshot: DeploymentSnapshot,
        product: MarketProduct,
    ) -> None:
        """Start from the warmup candles with a broker whose cancel can report fills."""
        self.store = store
        self.strategy = strategy
        self.snapshot = snapshot
        self.product = product
        self.broker = _RacingPaper()
        self.candles = _candles(30, low_offset=Decimal(0))
        # A remainder beside a position is admitted as an add, which the default policy denies.
        self.policy = compiled_default_risk_policy().model_copy(
            update={"allow_intra_strategy_pyramiding": True}
        )

    async def step(self) -> None:
        """Process the latest closed bar through the worker's revision fence."""
        deployment = self.snapshot.deployment
        self.snapshot = await process_closed_bar(
            self.snapshot,
            strategy=self.strategy,
            product=self.product,
            candles=self.candles,
            broker=self.broker,
            store=RevisionFencedStore(self.store, deployment.id, deployment.revision),
            risk_policy=self.policy,
        )

    async def expire_at(self, close: Decimal) -> None:
        """Close both wait bars at ``close`` without trading down to the resting bid."""
        for _ in range(2):
            self.candles += (
                Candle(
                    starts_at=self.candles[-1].starts_at + timedelta(hours=1),
                    open=close,
                    high=close + Decimal("0.5"),
                    low=close - Decimal("0.5"),
                    close=close,
                    volume=Decimal(10),
                ),
            )
            await self.step()

    def entries(self) -> list[Order]:
        """Entry buys, oldest first."""
        return sorted(
            (order for order in self.snapshot.orders if order.side is OrderSide.BUY),
            key=lambda order: order.created_at,
        )


async def _rested_book(product: MarketProduct | None = None) -> _Book:
    """Rest the first 129 bid of a repricing strategy."""
    store = InMemoryExecutionStore()
    strategy = _always_entry_strategy(on_unfilled_entry="reprice")
    snapshot = await _running_snapshot(store, strategy)
    await store.save_deployment(replace(snapshot.deployment, timeframe=strategy.timeframe))
    book = _Book(
        store=store,
        strategy=strategy,
        snapshot=await store.get_deployment(snapshot.deployment.id),
        product=product or _product(),
    )
    await book.step()
    assert [order.price for order in book.entries()] == [Decimal(129)]
    return book


def _limit(order: Order) -> Decimal:
    """The order's limit price, which every maker entry has."""
    assert order.price is not None
    return order.price


async def test_a_raced_partial_fill_and_its_replacement_stay_within_the_first_risk() -> None:
    """The bid moves from 129 to 131 after a quarter fills; total stop risk may not grow."""
    book = await _rested_book()
    original = book.entries()[0]
    stop = book.snapshot.deployment.pending_stop_price
    assert stop is not None
    budget = original.quantity * (_limit(original) - stop)
    filled = original.quantity / 4
    book.broker.cancel_filled = filled

    await book.expire_at(Decimal(131))

    position = book.snapshot.position
    assert position is not None
    assert (position.quantity, position.stop_price) == (filled, stop)
    replacement = book.entries()[1]
    assert replacement.status is OrderStatus.OPEN
    assert replacement.price == Decimal(131)
    unfilled = original.quantity - filled
    held_risk = filled * (position.entry_price - stop)
    # Without the cap the whole remainder would rest two dollars further from the stop.
    assert held_risk + unfilled * (Decimal(131) - stop) > budget
    assert 0 < replacement.quantity < unfilled
    combined = held_risk + replacement.quantity * (Decimal(131) - stop)
    assert combined <= budget
    # The cap is tight: at most one lot of risk is left unused.
    assert budget - combined < book.product.base_increment * (Decimal(131) - stop)


async def test_a_second_reprice_of_the_same_remainder_stays_within_the_first_risk() -> None:
    """The replacement is stored as an add and expires unfilled, but is still the remainder."""
    book = await _rested_book()
    original = book.entries()[0]
    stop = book.snapshot.deployment.pending_stop_price
    assert stop is not None
    budget = original.quantity * (_limit(original) - stop)
    filled = original.quantity / 4
    book.broker.cancel_filled = filled
    await book.expire_at(Decimal(131))
    book.broker.cancel_filled = Decimal(0)

    await book.expire_at(Decimal(133))

    first, second, third = book.entries()
    assert (first.status, second.status, third.status) == (
        OrderStatus.CANCELED,
        OrderStatus.CANCELED,
        OrderStatus.OPEN,
    )
    assert second.pyramid_add
    assert second.filled_quantity == 0
    assert third.price == Decimal(133)
    assert third.quantity < second.quantity
    position = book.snapshot.position
    assert position is not None
    combined = filled * (position.entry_price - stop) + third.quantity * (Decimal(133) - stop)
    assert combined <= budget


async def test_an_unfilled_reprice_keeps_its_fresh_stop_and_full_size() -> None:
    """With nothing filled there is no retained stop: size comes from the new levels alone."""
    book = await _rested_book()
    original = book.entries()[0]
    old_stop = book.snapshot.deployment.pending_stop_price
    assert old_stop is not None

    await book.expire_at(Decimal(131))

    replacement = book.entries()[1]
    assert book.snapshot.position is None
    assert book.snapshot.deployment.pending_stop_price != old_stop
    maximum = Decimal(book.strategy.sizing.max_quote_notional) / Decimal(131)
    lot = book.product.base_increment
    assert replacement.quantity == min(original.quantity, maximum // lot * lot)


async def test_a_remainder_too_small_to_exit_is_skipped_and_the_fill_kept() -> None:
    """A half-filled remainder the venue could not sell is named and never rested."""
    book = await _rested_book()
    original = book.entries()[0]
    stop = book.snapshot.deployment.pending_stop_price
    filled = original.quantity / 2
    book.broker.cancel_filled = filled
    # The remainder clears this minimum whole, but half of it would not.
    book.product = replace(book.product, base_min_size=original.quantity * Decimal("0.3"))

    with decision_observation_scope(enabled=True) as observed:
        await book.expire_at(Decimal(131))

    assert observed is not None
    assert observed.entry_skip is EntrySkipReason.EXIT_BELOW_VENUE_MINIMUM
    assert [order.id for order in book.entries()] == [original.id]
    assert book.snapshot.position is not None
    assert book.snapshot.position.quantity == filled
    assert book.snapshot.position.stop_price == stop
    assert book.snapshot.deployment.status is DeploymentStatus.RUNNING


def _order(
    quantity: str,
    *,
    filled: str = "0",
    age: int = 0,
    price: str = "100",
    side: OrderSide = OrderSide.BUY,
    status: OrderStatus = OrderStatus.CANCELED,
    pyramid_add: bool = False,
) -> Order:
    """One entry order created ``age`` hours ago."""
    created = utc_now() - timedelta(hours=age)
    return Order(
        id=uuid4(),
        deployment_id=uuid4(),
        intent_id=uuid4(),
        client_order_id=f"entry-{uuid4()}",
        side=side,
        kind=OrderKind.POST_ONLY_LIMIT,
        quantity=Decimal(quantity),
        filled_quantity=Decimal(filled),
        price=Decimal(price),
        status=status,
        created_at=created,
        updated_at=created,
        product_id="BTC-USD",
        pyramid_add=pyramid_add,
    )


async def _bounded(
    *orders: Order,
    entry: str,
    stop: str = "90",
    side: PositionSide = PositionSide.LONG,
    product: MarketProduct | None = None,
) -> Decimal | EntrySkipReason:
    """Bound the last order's remainder on a book that already holds a large position."""
    store = InMemoryExecutionStore()
    flat = await _running_snapshot(store, _always_entry_strategy())
    now = utc_now()
    position = Position(
        deployment_id=flat.deployment.id,
        quantity=Decimal(50),
        entry_price=Decimal(100),
        stop_price=Decimal(stop),
        target_price=None,
        entered_bar=now,
        updated_at=now,
        side=side,
        product_id="BTC-USD",
    )
    prior = orders[-1]
    return entry_reprice._bounded_remainder(
        replace(flat, position=position, positions=(position,), orders=orders),
        prior=prior,
        quantity=prior.quantity - prior.filled_quantity,
        entry_price=Decimal(entry),
        stop_price=Decimal(stop),
        target_price=None,
        side=side,
        product=product or _product(),
        minimum=Decimal(1),
    )


@pytest.mark.parametrize(
    ("side", "stop", "entry", "expected"),
    [
        (PositionSide.LONG, "90", "110", "3"),  # 6 unfilled x 10, now 20 from the stop.
        (PositionSide.LONG, "90", "95", "6"),  # Closer to the stop: never above the unfilled 6.
        (PositionSide.LONG, "95", "110", "2"),  # A trailed stop shrinks the old distance too.
        (PositionSide.SHORT, "110", "90", "3"),
        (PositionSide.SHORT, "110", "105", "6"),
    ],
)
async def test_the_cap_is_the_unfilled_share_of_the_old_risk(
    side: PositionSide, stop: str, entry: str, expected: str
) -> None:
    """Both sides scale the remainder by the old distance over the new one."""
    prior = _order(
        "10", filled="4", side=OrderSide.BUY if side is PositionSide.LONG else OrderSide.SELL
    )
    assert await _bounded(prior, side=side, stop=stop, entry=entry) == Decimal(expected)


async def test_the_cap_rounds_down_to_a_whole_lot() -> None:
    """A repeating quotient never rounds up past the risk budget."""
    product = replace(_product(), base_increment=Decimal("0.01"), base_min_size=Decimal("0.01"))
    # 6 x 10 / 13 = 4.615...
    bounded = await _bounded(_order("10", filled="4"), entry="103", product=product)
    assert bounded == Decimal("4.61")


async def test_a_stop_trailed_past_the_old_limit_leaves_nothing_to_rest() -> None:
    """The old order has no risk left at that stop, so any replacement would add some."""
    bounded = await _bounded(_order("10", filled="4"), stop="101", entry="110")
    assert bounded is EntrySkipReason.STOP_DISTANCE_NOT_POSITIVE


async def test_a_real_unfilled_add_is_not_capped_by_the_position_it_joins() -> None:
    """An add after a filled entry keeps its own sizing, even after an earlier reprice."""
    opened = _order("50", filled="50", age=3, status=OrderStatus.FILLED)
    add = _order("6", age=2, pyramid_add=True)
    repriced = _order("6", age=1, pyramid_add=True)
    assert await _bounded(opened, add, entry="110") == Decimal(6)
    assert await _bounded(opened, add, repriced, entry="110") == Decimal(6)


async def test_a_partly_filled_add_is_capped_on_its_own_remainder() -> None:
    """The position's other inventory neither shrinks nor widens the add's budget."""
    opened = _order("50", filled="50", age=2, status=OrderStatus.FILLED)
    add = _order("10", filled="4", age=1, pyramid_add=True)
    assert await _bounded(opened, add, entry="110") == Decimal(3)


async def test_a_remainder_is_traced_through_a_failed_read_of_its_first_order() -> None:
    """A cancelled order later marked UNKNOWN still identifies its remainder."""
    first = _order("10", filled="4", age=2, status=OrderStatus.UNKNOWN)
    first = replace(first, canceled_at=first.created_at)
    assert await _bounded(first, _order("6", age=1, pyramid_add=True), entry="110") == Decimal(3)


@pytest.mark.parametrize(("filled", "quantity"), [("0", "6"), ("1", "6")])
async def test_late_fill_invalidating_remainder_prevents_new_order(
    filled: str, quantity: str
) -> None:
    """Refuse a replacement that could consume the same risk twice."""
    first = _order("10", filled="5", age=2)
    prior = _order(quantity, filled=filled, age=1, pyramid_add=True, price="110")
    assert await _bounded(first, prior, entry="110") is EntrySkipReason.REPRICE_REMAINDER_UNCERTAIN


async def test_trailing_stop_reduces_the_budget_without_voiding_a_valid_reprice() -> None:
    """At 90 the first reprice was legal. At 95 only 30 price risk remains."""
    first = _order("10", filled="4", age=2)
    prior = _order("3", age=1, pyramid_add=True, price="110")
    assert await _bounded(first, prior, stop="95", entry="115") == Decimal("1.5")


async def test_late_fill_reduces_risk_even_when_the_remaining_lot_count_fits() -> None:
    """Five lots at ten risk less one filled at twenty leaves thirty for the next order."""
    first = _order("10", filled="5", age=2)
    prior = _order("4", filled="1", age=1, pyramid_add=True, price="110")
    assert await _bounded(first, prior, entry="110") == Decimal("1.5")


async def test_new_bar_after_abandonment_separates_a_real_add() -> None:
    """A later bar can place its own add, independent of an abandoned partial."""
    flat = await _running_snapshot(InMemoryExecutionStore(), _always_entry_strategy())
    first = _order("10", age=4, filled="5")
    first = replace(first, canceled_at=first.created_at + timedelta(minutes=30))
    add = _order("8", age=1, pyramid_add=True)
    intent = OrderIntent(
        id=add.intent_id,
        deployment_id=add.deployment_id,
        client_order_id=add.client_order_id,
        purpose=IntentPurpose.ENTRY,
        side=add.side,
        kind=add.kind,
        quantity=add.quantity,
        created_at=add.created_at,
        candle_starts_at=add.created_at - timedelta(hours=1),
    )
    snapshot = replace(flat, orders=(first, add), intents=(intent,))
    assert entry_reprice._partial_entry_chain(snapshot, add) == []


async def test_unrelated_market_does_not_break_or_extend_reprice_chain() -> None:
    """A cancelled partial on a sibling product never enters the calculation."""
    sibling = replace(_order("10", filled="5", age=2), product_id="ETH-USD")
    prior = _order("6", age=1, pyramid_add=True)
    assert await _bounded(sibling, prior, entry="110") == Decimal(6)


async def test_futures_remainders_are_only_quantized(monkeypatch: pytest.MonkeyPatch) -> None:
    """Contract books keep their existing path and never reach the spot checks."""

    def _unexpected(**kwargs: object) -> None:
        del kwargs
        pytest.fail("the spot size check ran on a futures product")

    monkeypatch.setattr(entry_reprice, "spot_size_skip", _unexpected)
    futures = replace(_product(), product_id="BIP-20DEC30-CDE")
    bounded = await _bounded(_order("10", filled="4"), entry="110", product=futures)
    assert bounded == Decimal(6)
