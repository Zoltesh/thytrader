"""Price, size, and key one closed-bar entry order.

Awaits the broker's maker limit price, sizes a new book or a same-side pyramid add
at the entry fee rate, stamps the pending stop and target levels on the book, and
derives the deterministic signal intent key that deduplicates entry intents.
"""

from __future__ import annotations

from dataclasses import replace
from decimal import Decimal
import inspect
from typing import TYPE_CHECKING

from thytrader.execution.broker import BrokerError
from thytrader.execution.capital import live_sizing_cash
from thytrader.market_data.instrument_ids import is_futures_product_id
from thytrader.strategies.models import atr_trailing_stop
from thytrader.trading.exposure import working_entry_notional
from thytrader.trading.futures_book import current_futures_book, futures_book_equity
from thytrader.trading.geometry import EntrySkipReason
from thytrader.trading.ids import utc_now
from thytrader.trading.ledger import PAPER_MAKER_FEE_RATE, effective_paper_fee_rates
from thytrader.trading.models import (
    Deployment,
    DeploymentMode,
    DeploymentSnapshot,
    IntentPurpose,
    OrderSide,
    PositionSide,
    RuntimePhase,
    resolved_product_id,
    snapshot_positions,
    with_runtime,
)
from thytrader.trading.sizing import (
    SizedEntry,
    quantize_to_increment,
    size_entry_or_skip,
    size_pyramid_add_or_skip,
)
from thytrader.trading.spot_sizing import spot_size_skip

if TYPE_CHECKING:
    from datetime import datetime
    from uuid import UUID

    from thytrader.exchanges.fees import FeeProfile
    from thytrader.execution.broker import Broker
    from thytrader.market_data.models import MarketProduct
    from thytrader.strategies.models import StrategyDefinition
    from thytrader.trading.store import ExecutionStore


async def _sizing_snapshot(
    snapshot: DeploymentSnapshot, store: ExecutionStore
) -> DeploymentSnapshot:
    """Include sibling working orders for sizing without changing the focused book.

    An instrument overlay retains all positions but filters orders and intents. Read
    the full ledger at sizing time, including cancellations made during this bar.
    """
    if snapshot.accounting_complete:
        return snapshot
    ledger = await store.get_accounting_snapshot(snapshot.deployment.id)
    return replace(
        snapshot, positions=snapshot_positions(ledger), orders=ledger.orders, intents=ledger.intents
    )


def _size_entry_or_add(
    snapshot: DeploymentSnapshot,
    *,
    strategy: StrategyDefinition,
    product: MarketProduct,
    entry_price: Decimal,
    atr: Decimal,
    side: PositionSide,
    is_pyramid_add: bool,
    fee_profile: FeeProfile | None = None,
) -> SizedEntry | EntrySkipReason:
    """Size a new book or a same-side add against remaining quote cash, or name the skip."""
    if (
        (strategy.entry.economic_guard is not None or is_futures_product_id(product.product_id))
        and snapshot.deployment.mode is DeploymentMode.LIVE
        and fee_profile is None
    ):
        return EntrySkipReason.ECONOMICS_FEE_UNAVAILABLE
    fee_rate = _entry_fee_rate(snapshot.deployment, fee_profile=fee_profile)
    sizing_cash = (
        futures_book_equity(snapshot, {product.product_id: entry_price})
        if snapshot.deployment.mode is DeploymentMode.LIVE
        and is_futures_product_id(product.product_id)
        else live_sizing_cash(snapshot.deployment)
    )
    if sizing_cash is None:
        return EntrySkipReason.SIZING_CASH_UNAVAILABLE
    if not is_pyramid_add:
        futures = current_futures_book(snapshot.deployment.id)
        sized = size_entry_or_skip(
            strategy=strategy,
            cash=sizing_cash,
            entry_price=entry_price,
            atr=atr,
            product=product,
            fee_rate=fee_rate,
            side=side,
            margin=None if futures is None else futures.margin,
        )
    else:
        position = snapshot.position
        if position is None:
            return EntrySkipReason.NO_OPEN_POSITION
        sized = size_pyramid_add_or_skip(
            strategy=strategy,
            cash=sizing_cash,
            entry_price=entry_price,
            existing_stop=position.stop_price,
            existing_target=position.target_price,
            product=product,
            fee_rate=fee_rate,
            side=side,
        )
    if isinstance(sized, EntrySkipReason) or is_futures_product_id(product.product_id):
        return sized
    return _within_strategy_budget(
        sized,
        room=_strategy_exposure_room(snapshot, strategy=strategy, sizing_cash=sizing_cash),
        strategy=strategy,
        product=product,
    )


def _strategy_exposure_room(
    snapshot: DeploymentSnapshot, *, strategy: StrategyDefinition, sizing_cash: Decimal
) -> Decimal:
    """What is left of a spot document's one strategy exposure budget; may be negative.

    ``max_strategy_exposure_fraction`` is shared by every product of the document, as in
    the backtest kernel: its base is sizing cash plus long inventory at cost, less short
    inventory, and open inventory plus every working entry or add on any product counts
    against it. A working order being replaced is cancelled before its replacement sizes.
    """
    deployment = snapshot.deployment
    capital = deployment.cash if deployment.mode is DeploymentMode.PAPER else sizing_cash
    committed = Decimal(0)
    products = {deployment.product_id}
    for position in snapshot_positions(snapshot):
        cost = position.quantity * position.entry_price
        committed += cost
        capital += -cost if position.side is PositionSide.SHORT else cost
        products.add(resolved_product_id(position.product_id, deployment))
    # Allocated sizing cash already subtracts reserved buying power. Use the full
    # allocation as the limit base so working orders only reduce the room once.
    allocation = deployment.allocated_capital
    if allocation is not None:
        if deployment.mode is DeploymentMode.LIVE:
            capital = allocation
        elif deployment.portfolio_id is not None:
            capital = min(capital, allocation)
    products.update(resolved_product_id(order.product_id, deployment) for order in snapshot.orders)
    for product_id in products:
        committed += working_entry_notional(snapshot, product_id)
    return capital * Decimal(strategy.portfolio_limits.max_strategy_exposure_fraction) - committed


def _within_strategy_budget(
    sized: SizedEntry,
    *,
    room: Decimal,
    strategy: StrategyDefinition,
    product: MarketProduct,
) -> SizedEntry | EntrySkipReason:
    """Round a spot order down to the shared budget's room, rechecking every minimum."""
    if sized.notional <= room:
        return sized
    quantity = quantize_to_increment(
        max(room, Decimal(0)) / sized.entry_price, product.base_increment
    )
    skip = spot_size_skip(
        quantity=quantity,
        entry_price=sized.entry_price,
        stop_price=sized.stop_price,
        target_price=sized.target_price,
        side=PositionSide(strategy.entry.side),
        product=product,
        minimum=Decimal(strategy.sizing.min_quote_notional),
    )
    if skip is not None:
        return skip
    return replace(sized, quantity=quantity, notional=quantity * sized.entry_price)


def _runtime_for_admitted_entry(
    deployment: Deployment,
    *,
    sized: SizedEntry,
    strategy: StrategyDefinition,
    is_pyramid_add: bool,
) -> tuple[Deployment, bool]:
    """Stamp pending-entry or keep OPEN, and decide whether live brackets attach.

    A Coinbase attached ``trigger_bracket_gtc`` needs a take-profit limit, so an entry
    without a target never attaches; its stop-only protection rests after the fill.
    """
    if is_pyramid_add:
        pending = with_runtime(
            deployment,
            updated_at=utc_now(),
            phase=RuntimePhase.OPEN,
            pending_entry_bars=0,
        )
        return pending, False
    pending = with_runtime(
        _with_pending_levels(
            deployment, stop_price=sized.stop_price, target_price=sized.target_price
        ),
        updated_at=utc_now(),
        phase=RuntimePhase.PENDING_ENTRY,
        pending_entry_bars=0,
    )
    attach = _attaches_bracket(
        deployment,
        strategy=strategy,
        target_price=sized.target_price,
        product_id=deployment.product_id,
    )
    return pending, attach


def _attaches_bracket(
    deployment: Deployment,
    *,
    strategy: StrategyDefinition,
    target_price: Decimal | None,
    product_id: str,
) -> bool:
    """Whether a new (non-pyramid) entry carries a venue-attached TP/SL bracket.

    It needs a take-profit and no ATR trail; a live futures entry never attaches, because
    the futures adapter cannot verify an attached bracket and refuses the order. A first
    entry and its reprice share this one rule.
    """
    return (
        target_price is not None
        and atr_trailing_stop(strategy.exits) is None
        and not (deployment.mode is DeploymentMode.LIVE and is_futures_product_id(product_id))
    )


def _with_pending_levels(
    deployment: Deployment, *, stop_price: Decimal, target_price: Decimal | None
) -> Deployment:
    """Replace both pending levels; a None target (no take-profit) clears any stale one."""
    cleared = with_runtime(deployment, updated_at=utc_now(), clear_pending_levels=True)
    return with_runtime(
        cleared,
        updated_at=utc_now(),
        pending_stop_price=stop_price,
        pending_target_price=target_price,
    )


async def _await_maker_limit(
    broker: Broker,
    *,
    product_id: str,
    mark: Decimal,
    side: OrderSide,
) -> Decimal:
    """Await maker_limit_price whether the broker implements it as async or sync.

    CoinbaseRestBroker keeps a sync implementation (owned by a sibling slice); paper
    and tests may be sync or async. Network I/O wrapping stays outside this helper.
    """
    result = broker.maker_limit_price(product_id=product_id, mark=mark, side=side)
    if inspect.isawaitable(result):
        awaited = await result
        if isinstance(awaited, Decimal):
            return awaited
        raise BrokerError("Maker entry price is unavailable.")
    if isinstance(result, Decimal):
        return result
    raise BrokerError("Maker entry price is unavailable.")


def _signal_intent_key(
    deployment_id: UUID, purpose: IntentPurpose, candle_starts_at: datetime, product_id: str
) -> str:
    """Stable command/signal identity used to deduplicate order intents."""
    stamp = candle_starts_at.strftime("%Y%m%dT%H%M")
    return f"{deployment_id}:{purpose.value}:{product_id}:{stamp}"[:128]


def _entry_fee_rate(deployment: Deployment, *, fee_profile: FeeProfile | None = None) -> Decimal:
    """Size entries with paper assumptions or the live Coinbase maker tier when available."""
    if deployment.mode is DeploymentMode.PAPER:
        maker_fee_rate, _taker_fee_rate = effective_paper_fee_rates(
            deployment.paper_maker_fee_rate, deployment.paper_taker_fee_rate
        )
        return maker_fee_rate
    if fee_profile is not None:
        return fee_profile.maker_fee_rate
    return PAPER_MAKER_FEE_RATE
