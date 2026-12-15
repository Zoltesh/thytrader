"""Working-entry management for the closed-bar loop: wait, cancel, or reprice.

Counts wait bars on a resting entry, cancels it once the wait expires, and either
abandons it or rests a replacement post-only order for the remaining quantity after
re-sizing and risk re-admission, keeping the stop and target geometry legal. A spot
remainder of a partly filled entry keeps its retained stop and never risks more at it
than the unfilled part of the order it replaces did.
"""

from __future__ import annotations

from decimal import ROUND_DOWN, Decimal, localcontext
from typing import TYPE_CHECKING

from thytrader.execution.attached import remaining_quantity
from thytrader.execution.breaker_pause import _bar_observation, _pause_for_breaker
from thytrader.execution.broker import BrokerError
from thytrader.execution.decision_scope import note_entry_skip
from thytrader.execution.entry import _sizing_atr
from thytrader.execution.entry_admission import _entry_verdict
from thytrader.execution.entry_sizing import (
    _attaches_bracket,
    _await_maker_limit,
    _signal_intent_key,
    _size_entry_or_add,
    _sizing_snapshot,
    _with_pending_levels,
)
from thytrader.execution.reconcile import ingest_order_fills
from thytrader.execution.runtime_ops import (
    _active_entry,
    _cancel_one_order,
    _flatten_pending,
    _pause,
)
from thytrader.execution.submit import order_left_nothing_working, submit_intent
from thytrader.market_data.instrument_ids import is_futures_product_id
from thytrader.risk.models import RiskDecision, compiled_default_risk_policy, pauses_risk_increasing
from thytrader.trading.fill_ledger import applied_fill_quantity, creation_order
from thytrader.trading.geometry import EntrySkipReason
from thytrader.trading.ids import utc_now
from thytrader.trading.lifecycle import can_reprice_risk_up
from thytrader.trading.models import (
    DeploymentMode,
    DeploymentSnapshot,
    IntentPurpose,
    Order,
    OrderKind,
    OrderStatus,
    PositionSide,
    RuntimePhase,
    resolved_product_id,
    with_runtime,
)
from thytrader.trading.sizing import quantize_to_increment
from thytrader.trading.spot_sizing import spot_size_skip

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from thytrader.exchanges.fees import FeeProfile
    from thytrader.execution.broker import Broker
    from thytrader.market_data.models import Candle, MarketProduct
    from thytrader.risk.models import RiskPolicyDefinition
    from thytrader.strategies.models import StrategyDefinition
    from thytrader.trading.store import ExecutionStore


CANCEL_RACE_FILLS_PENDING_DETAIL = (
    "Cancelled entry reported executions that are not readable yet; reconcile before resuming."
)


async def _manage_working_entry(
    snapshot: DeploymentSnapshot,
    *,
    strategy: StrategyDefinition,
    candles: Sequence[Candle],
    candle: Candle,
    product: MarketProduct,
    broker: Broker,
    store: ExecutionStore,
    marks: Mapping[str, Decimal] | None,
    live_base_available: Decimal | None,
    risk_policy: RiskPolicyDefinition | None,
    portfolio: Sequence[DeploymentSnapshot],
    fee_profile: FeeProfile | None = None,
) -> DeploymentSnapshot:
    """Wait, cancel, or reprice a working entry remainder in any phase."""
    deployment = snapshot.deployment
    waited = deployment.pending_entry_bars + 1
    open_entry = _active_entry(snapshot)
    if open_entry is None:
        has_position = snapshot.position is not None
        if has_position:
            cleared = with_runtime(deployment, updated_at=utc_now(), pending_entry_bars=0)
            await store.save_deployment(cleared)
            return await store.get_deployment(deployment.id)
        return await _flatten_pending(snapshot, store=store, cooldown_bars=1)
    if open_entry.status is not OrderStatus.OPEN or open_entry.venue_order_id is None:
        return await _pause(
            snapshot,
            store=store,
            detail="Entry order is unconfirmed; reconcile before retrying.",
        )
    if waited < strategy.execution.max_entry_wait_bars:
        waited_state = with_runtime(deployment, updated_at=utc_now(), pending_entry_bars=waited)
        await store.save_deployment(waited_state)
        return await store.get_deployment(deployment.id)
    # An expired entry is cancelled even when the book may not reprice (paused, latched,
    # disarmed): left resting it could still fill after entries were blocked.
    snapshot = await _cancel_one_order(open_entry, broker=broker, store=store)
    remaining = _active_entry(snapshot)
    if remaining is not None and remaining.status is not OrderStatus.CANCELED:
        return await _pause(
            snapshot,
            store=store,
            detail="Unfilled entry could not be canceled before retrying.",
        )
    # The cancel can report executions that raced it. They are applied before deciding to
    # abandon or replace: abandoning first would clear the stop their position needs.
    snapshot, prior, settled = await _apply_cancel_race_fills(
        snapshot, order=open_entry, broker=broker, store=store, product_id=product.product_id
    )
    if not settled:
        return await _pause(snapshot, store=store, detail=CANCEL_RACE_FILLS_PENDING_DETAIL)
    has_position = snapshot.position is not None
    if strategy.execution.on_unfilled_entry == "reprice" and can_reprice_risk_up(
        snapshot.deployment
    ):
        phase = RuntimePhase.OPEN if has_position else RuntimePhase.PENDING_ENTRY
        return await _reprice_entry(
            snapshot,
            strategy=strategy,
            candles=candles,
            candle=candle,
            product=product,
            broker=broker,
            store=store,
            prior=prior,
            marks=marks,
            live_base_available=live_base_available,
            phase=phase,
            risk_policy=risk_policy,
            portfolio=portfolio,
            fee_profile=fee_profile,
        )
    if has_position:
        abandoned = with_runtime(snapshot.deployment, updated_at=utc_now(), pending_entry_bars=0)
        await store.save_deployment(abandoned)
        return await store.get_deployment(snapshot.deployment.id)
    return await _flatten_pending(
        snapshot, store=store, cooldown_bars=max(strategy.entry.cooldown_bars, 1)
    )


async def _reprice_entry(
    snapshot: DeploymentSnapshot,
    *,
    strategy: StrategyDefinition,
    candles: Sequence[Candle],
    candle: Candle,
    product: MarketProduct,
    broker: Broker,
    store: ExecutionStore,
    prior: Order,
    marks: Mapping[str, Decimal] | None = None,
    live_base_available: Decimal | None = None,
    phase: RuntimePhase = RuntimePhase.PENDING_ENTRY,
    risk_policy: RiskPolicyDefinition | None = None,
    portfolio: Sequence[DeploymentSnapshot] = (),
    fee_profile: FeeProfile | None = None,
) -> DeploymentSnapshot:
    """Submit a replacement post-only entry at remaining qty after sizing and risk re-admission."""
    remaining_qty = remaining_quantity(prior)
    is_pyramid = phase is RuntimePhase.OPEN or snapshot.position is not None
    if remaining_qty <= 0 or not can_reprice_risk_up(snapshot.deployment):
        # Nothing is left to rest (the cancel found it filled) or the book may not take risk.
        return await _abandon_reprice(
            snapshot, store=store, strategy=strategy, is_pyramid=is_pyramid
        )
    try:
        entry_price = await _await_maker_limit(
            broker, product_id=product.product_id, mark=candle.close, side=prior.side
        )
    except BrokerError:
        return await _abandon_reprice(
            snapshot, store=store, strategy=strategy, is_pyramid=is_pyramid
        )
    # The first entry's prerequisites, including a futures book's binding, margin and
    # funding evidence, also gate its replacement.
    atr = _sizing_atr(snapshot, strategy=strategy, candles=candles, product_id=product.product_id)
    if not isinstance(atr, Decimal):
        return await _abandon_reprice(
            snapshot, store=store, strategy=strategy, is_pyramid=is_pyramid
        )
    side = PositionSide(strategy.entry.side)
    sized = _size_entry_or_add(
        await _sizing_snapshot(snapshot, store),
        strategy=strategy,
        product=product,
        entry_price=entry_price,
        atr=atr,
        side=side,
        is_pyramid_add=is_pyramid,
        fee_profile=fee_profile,
    )
    if isinstance(sized, EntrySkipReason):
        note_entry_skip(sized)
        return await _abandon_reprice(
            snapshot, store=store, strategy=strategy, is_pyramid=is_pyramid
        )
    # Price, size, risk admission and submission must describe the same order.
    # A cancel can race a partial fill. Never increase the unfilled remainder.
    entry_price = sized.entry_price
    stop_price, target_price = sized.stop_price, sized.target_price
    bounded_qty = _bounded_remainder(
        snapshot,
        prior=prior,
        quantity=min(remaining_qty, sized.quantity),
        entry_price=entry_price,
        stop_price=stop_price,
        target_price=target_price,
        side=side,
        product=product,
        minimum=Decimal(strategy.sizing.min_quote_notional),
    )
    if isinstance(bounded_qty, EntrySkipReason):
        note_entry_skip(bounded_qty)
        return await _abandon_reprice(
            snapshot, store=store, strategy=strategy, is_pyramid=is_pyramid
        )
    remaining_qty = bounded_qty
    notional = entry_price * remaining_qty
    if (
        remaining_qty <= 0
        or remaining_qty < product.base_min_size
        or notional < max(product.quote_min_size, Decimal(strategy.sizing.min_quote_notional))
        or notional > Decimal(strategy.sizing.max_quote_notional)
        or (
            target_price is not None
            and (
                target_price <= entry_price
                if side is PositionSide.LONG
                else target_price >= entry_price
            )
        )
    ):
        return await _abandon_reprice(
            snapshot, store=store, strategy=strategy, is_pyramid=is_pyramid
        )
    policy = risk_policy or compiled_default_risk_policy()
    admitted = await _entry_verdict(
        snapshot,
        store=store,
        product_id=product.product_id,
        notional=notional,
        quantity=remaining_qty,
        risk_policy=policy,
        portfolio=portfolio,
        observation=_bar_observation(
            product_id=product.product_id,
            candle=candle,
            proposed_price=entry_price,
            marks=marks,
        ),
        is_pyramid_add=is_pyramid,
        readmits_working_entry=True,
    )
    if admitted.decision is RiskDecision.DENY:
        if pauses_risk_increasing(admitted.reason_code):
            return await _pause_for_breaker(
                snapshot, store=store, portfolio=portfolio, verdict=admitted
            )
        return await _abandon_reprice(
            snapshot, store=store, strategy=strategy, is_pyramid=is_pyramid
        )
    if (
        side is PositionSide.SHORT
        and snapshot.deployment.mode is DeploymentMode.LIVE
        and not is_futures_product_id(product.product_id)
        and (live_base_available is None or live_base_available < remaining_qty)
    ):
        return await _pause(
            snapshot,
            store=store,
            detail=(
                "INSUFFICIENT_BASE_FOR_SPOT_SHORT: Coinbase spot shorts require available base."
            ),
        )
    return await _submit_repriced_entry(
        snapshot,
        strategy=strategy,
        broker=broker,
        store=store,
        product=product,
        candle=candle,
        prior=prior,
        remaining_qty=remaining_qty,
        entry_price=entry_price,
        stop_price=stop_price,
        target_price=target_price,
        is_pyramid=is_pyramid,
        phase=phase,
        attach=not is_pyramid
        and _attaches_bracket(
            snapshot.deployment,
            strategy=strategy,
            target_price=target_price,
            product_id=product.product_id,
        ),
    )


def _bounded_remainder(
    snapshot: DeploymentSnapshot,
    *,
    prior: Order,
    quantity: Decimal,
    entry_price: Decimal,
    stop_price: Decimal,
    target_price: Decimal | None,
    side: PositionSide,
    product: MarketProduct,
    minimum: Decimal,
) -> Decimal | EntrySkipReason:
    """Clamp a replacement to its final venue quantity, or name why spot cannot rest it.

    Futures keep their own contract sizing and are only quantized here.
    """
    if is_futures_product_id(product.product_id):
        return quantize_to_increment(quantity, product.base_increment)
    chain = _partial_entry_chain(snapshot, prior) if snapshot.position is not None else []
    if chain:
        capped = _retained_stop_quantity(
            chain, entry_price=entry_price, stop_price=stop_price, side=side
        )
        if isinstance(capped, EntrySkipReason):
            return capped
        quantity = min(quantity, capped)
    quantity = quantize_to_increment(quantity, product.base_increment)
    skip = spot_size_skip(
        quantity=quantity,
        entry_price=entry_price,
        stop_price=stop_price,
        target_price=target_price,
        side=side,
        product=product,
        minimum=minimum,
    )
    return quantity if skip is None else skip


def _partial_entry_chain(snapshot: DeploymentSnapshot, prior: Order) -> list[Order]:
    """Return cancelled same-market replacements from the first partial onward.

    A remainder beside its own partial is stored as an add. An intent on a candle that
    *started* after the previous cancellation cannot be that order's replacement.
    Without this evidence, an add beside an abandoned partial is treated conservatively.
    """
    market = resolved_product_id(prior.product_id, snapshot.deployment)
    earlier = sorted(
        (
            order
            for order in snapshot.orders
            if order.parent_order_id is None
            and resolved_product_id(order.product_id, snapshot.deployment) == market
            and order.side is prior.side
            and order.kind in {OrderKind.POST_ONLY_LIMIT, OrderKind.MARKETABLE}
            and creation_order(order) < creation_order(prior)
        ),
        key=creation_order,
        reverse=True,
    )
    starts = {intent.id: intent.candle_starts_at for intent in snapshot.intents}
    chain = [prior]
    for order in earlier:
        # A later failed read can mark a cancelled order UNKNOWN, retaining its cancel time.
        canceled = order.status is OrderStatus.CANCELED or order.canceled_at is not None
        if not chain[-1].pyramid_add or not canceled:
            break
        start = starts.get(chain[-1].intent_id)
        if order.canceled_at is not None and start is not None and order.canceled_at <= start:
            break
        chain.append(order)
    chain.reverse()
    for index, order in enumerate(chain):
        if order.filled_quantity > 0:
            return chain[index:]
    return []


def _retained_stop_quantity(
    chain: list[Order], *, entry_price: Decimal, stop_price: Decimal, side: PositionSide
) -> Decimal | EntrySkipReason:
    """Carry the tightest remaining price risk through a sequence of partial fills.

    A trailed stop can shrink an earlier allowance. Apply that smaller budget to the
    next order without invalidating a previous placement made at a different stop.
    """
    sign = Decimal(1) if side is PositionSide.LONG else Decimal(-1)
    with localcontext() as context:
        context.prec = 64
        context.rounding = ROUND_DOWN
        distance = (entry_price - stop_price) * sign
        if distance <= 0:
            return EntrySkipReason.STOP_DISTANCE_NOT_POSITIVE
        budget: Decimal | None = None
        previous: Order | None = None
        for order in chain:
            if previous is not None and order.quantity > remaining_quantity(previous):
                return EntrySkipReason.REPRICE_REMAINDER_UNCERTAIN
            if order.price is None or (order.price - stop_price) * sign <= 0:
                return EntrySkipReason.STOP_DISTANCE_NOT_POSITIVE
            risk = (order.price - stop_price) * sign
            allowance = remaining_quantity(order) * risk
            if budget is not None:
                allowance = min(allowance, budget - order.filled_quantity * risk)
            if allowance <= 0:
                return EntrySkipReason.REPRICE_REMAINDER_UNCERTAIN
            budget = allowance
            previous = order
        if budget is None:
            return EntrySkipReason.REPRICE_REMAINDER_UNCERTAIN
        return budget / distance


async def _abandon_reprice(
    snapshot: DeploymentSnapshot,
    *,
    store: ExecutionStore,
    strategy: StrategyDefinition,
    is_pyramid: bool,
) -> DeploymentSnapshot:
    """Give up a reprice without pausing, as an unfilled cancel would.

    The working entry is already cancelled. Leaving the book pending entry with nothing
    working would read as a split lifecycle and pause it, but a reprice that cannot go
    ahead (no maker price or ATR, a sizing skip, a non-breaker denial such as the BTC-beta
    cap of ADR 0125, or a replacement the venue rejected) only skips this entry. A pyramid
    add keeps its position and stops waiting; a flat book returns to flat with the entry
    cooldown. The latest row is reloaded so the write carries the current revision.
    """
    latest = await store.get_deployment(snapshot.deployment.id)
    if is_pyramid:
        abandoned = with_runtime(latest.deployment, updated_at=utc_now(), pending_entry_bars=0)
        await store.save_deployment(abandoned)
        return await store.get_deployment(snapshot.deployment.id)
    return await _flatten_pending(
        latest, store=store, cooldown_bars=max(strategy.entry.cooldown_bars, 1)
    )


async def _submit_repriced_entry(
    snapshot: DeploymentSnapshot,
    *,
    strategy: StrategyDefinition,
    broker: Broker,
    store: ExecutionStore,
    product: MarketProduct,
    candle: Candle,
    prior: Order,
    remaining_qty: Decimal,
    entry_price: Decimal,
    stop_price: Decimal,
    target_price: Decimal | None,
    is_pyramid: bool,
    phase: RuntimePhase,
    attach: bool,
) -> DeploymentSnapshot:
    """Persist pending levels and rest the replacement maker order."""
    reset = with_runtime(snapshot.deployment, updated_at=utc_now(), pending_entry_bars=0)
    if not is_pyramid:
        reset = _with_pending_levels(reset, stop_price=stop_price, target_price=target_price)
    await store.save_deployment(reset)
    order = await submit_intent(
        store=store,
        broker=broker,
        deployment_id=snapshot.deployment.id,
        product_id=product.product_id,
        purpose=IntentPurpose.ENTRY,
        side=prior.side,
        kind=OrderKind.POST_ONLY_LIMIT,
        quantity=remaining_qty,
        price=entry_price,
        candle=candle,
        stop_trigger_price=stop_price if attach else None,
        take_profit_price=target_price if attach else None,
        pyramid_add=is_pyramid,
        idempotency_key=_signal_intent_key(
            snapshot.deployment.id, IntentPurpose.ENTRY, candle.starts_at, product.product_id
        ),
    )
    if order.status is OrderStatus.UNKNOWN:
        return await _pause(
            await store.get_deployment(snapshot.deployment.id),
            store=store,
            detail="Repriced entry submit is unconfirmed.",
        )
    if order_left_nothing_working(order):
        return await _abandon_reprice(
            snapshot, store=store, strategy=strategy, is_pyramid=is_pyramid
        )
    if order.status is OrderStatus.FILLED:
        # The create path can report a fill at once; apply it now so the phase follows the
        # position instead of a pending entry with nothing working.
        await ingest_order_fills(
            await store.get_deployment(snapshot.deployment.id),
            order=order,
            broker=broker,
            store=store,
            product_id=product.product_id,
        )
    # Build on the saved row: ``reset`` carries the revision before its own save.
    latest = await store.get_deployment(snapshot.deployment.id)
    pending = with_runtime(
        latest.deployment,
        updated_at=utc_now(),
        phase=RuntimePhase.OPEN if latest.position is not None else phase,
        pending_entry_bars=0,
    )
    await store.save_deployment(pending)
    return await store.get_deployment(snapshot.deployment.id)


async def _apply_cancel_race_fills(
    snapshot: DeploymentSnapshot,
    *,
    order: Order,
    broker: Broker,
    store: ExecutionStore,
    product_id: str,
) -> tuple[DeploymentSnapshot, Order, bool]:
    """Apply executions the cancel reported; ``False`` while some are not readable yet."""
    current = next((item for item in snapshot.orders if item.id == order.id), order)
    if current.filled_quantity <= applied_fill_quantity(snapshot, current.id):
        return snapshot, current, True
    await ingest_order_fills(
        snapshot, order=current, broker=broker, store=store, product_id=product_id
    )
    snapshot = await store.get_deployment(snapshot.deployment.id)
    current = next((item for item in snapshot.orders if item.id == order.id), current)
    return snapshot, current, current.filled_quantity <= applied_fill_quantity(snapshot, current.id)
