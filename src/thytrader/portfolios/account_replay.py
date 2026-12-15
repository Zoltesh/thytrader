"""Replay spot sleeves on one account clock, retaining their original allocations.

The independent results remain useful baselines. This optional second pass re-evaluates
the exact signal sources so a refused order cannot contribute a later exit or volume.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, localcontext
from heapq import merge
from itertools import groupby
from operator import itemgetter
from typing import TYPE_CHECKING, Literal

from thytrader.backtest.broker import FillModel
from thytrader.backtest.kernel import (
    _SIMULATION_CONTEXT,
    _advance_book,
    _finish_books,
    _validated_inputs,
)
from thytrader.backtest.kernel_bars import _bar_interval, _candle_map
from thytrader.backtest.kernel_results import _equity_point
from thytrader.backtest.kernel_spot import pinned_spot_product
from thytrader.backtest.kernel_state import _Book, _Costs, _Tally
from thytrader.backtest.service import (
    _additional_htf_candles,
    _additional_indicator_candles,
    _additional_instrument_candles,
    _indicator_timeframe_candles,
    _optional_htf_candles,
    reference_instrument_candles,
)
from thytrader.backtest.volume_fees import RollingFees
from thytrader.decimal_text import canonical_decimal
from thytrader.evaluation.models import research_run_fingerprint
from thytrader.evaluation.signal_evaluator import evaluate_signal_trace
from thytrader.portfolios.backtest import SharedAccountReplay
from thytrader.portfolios.combine import PortfolioCombinationError
from thytrader.strategies.models import lockstep_product_ids

if TYPE_CHECKING:
    from collections.abc import Iterator, Sequence
    from datetime import datetime, timedelta

    from thytrader.backtest.models import BacktestTrade
    from thytrader.backtest.service import VerifiedCandleReader
    from thytrader.evaluation.models import ResearchRunSpecification
    from thytrader.portfolios.backtest import PortfolioBacktestPlan
    from thytrader.portfolios.combine import SleeveRun
    from thytrader.portfolios.models import PortfolioLimits
    from thytrader.strategies.models import StrategyDefinition

_ZERO = Decimal(0)


@dataclass(slots=True)
class _Sleeve:
    """Keep cash and the latest mark on each sleeve clock."""

    strategy: StrategyDefinition
    books: dict[str, _Book]
    bar: timedelta
    cash: Decimal
    equity: Decimal

    def events(
        self, plan: PortfolioBacktestPlan, index: int
    ) -> Iterator[tuple[datetime, int, int]]:
        """Yield close times, never the start time of an unfinished longer candle."""
        count = (plan.evaluation_end - plan.evaluation_start) // self.bar
        for offset in range(count):
            yield plan.evaluation_start + self.bar * (offset + 1), index, offset


def _load(
    plan: PortfolioBacktestPlan,
    run: SleeveRun,
    specification: ResearchRunSpecification,
    strategy: StrategyDefinition,
    datasets: VerifiedCandleReader,
) -> _Sleeve:
    """Reverify the exact child inputs before reconstructing that sleeve's signal trace."""
    spec, strategy = _validated_inputs(specification, strategy)
    if (
        spec.instrument_contract is not None
        or spec.costs != plan.costs
        or spec.evaluation.starts_at != plan.evaluation_start
        or spec.evaluation.ends_at != plan.evaluation_end
        or spec.strategy_fingerprint != run.planned.strategy_fingerprint
        or spec.capital.quote_currency != plan.quote_currency
        or Decimal(spec.capital.initial_quote_balance) != Decimal(run.planned.capital_quote)
        or research_run_fingerprint(spec) != run.run_fingerprint
        or run.result.run_fingerprint != run.run_fingerprint
    ):
        raise PortfolioCombinationError("Shared replay needs the exact planned spot sources.")
    interval = _bar_interval(spec, strategy)
    primary = strategy.instrument.product_id
    prices = _additional_instrument_candles(datasets, spec)
    prices[primary] = datasets.load_candles(spec.dataset_fingerprint)
    htf = _additional_htf_candles(datasets, spec)
    htf[primary] = _optional_htf_candles(datasets, spec)
    clocks = _additional_indicator_candles(datasets, spec)
    clocks[primary] = _indicator_timeframe_candles(datasets, spec)
    references = reference_instrument_candles(datasets, spec)
    books = {}
    for product in lockstep_product_ids(strategy):
        candles = prices[product]
        trace = evaluate_signal_trace(
            spec,
            strategy,
            candles,
            htf.get(product, ()),
            clocks.get(product),
            reference_candles=references,
        )
        books[product] = _Book(
            product,
            _candle_map(spec, candles, interval),
            {record.candle_starts_at: record for record in trace.records},
            spot_product=pinned_spot_product(spec.costs.execution_stress, product),
        )
    cash = Decimal(spec.capital.initial_quote_balance)
    return _Sleeve(strategy, books, interval.duration, cash, cash)


@dataclass(slots=True)
class _Budget:
    """Track shared entry room and latched portfolio loss limits."""

    limits: PortfolioLimits
    capital: Decimal
    peak: Decimal
    day_open: Decimal
    drawdown: Decimal = _ZERO
    breaker: Literal["daily_loss", "drawdown"] | None = None

    def room(self, books: Sequence[_Book], target: _Book) -> Decimal:
        """Exclude the current book. The kernel rechecks its inventory after matching."""
        if self.breaker:
            return _ZERO
        total = self.capital * Decimal(self.limits.max_total_exposure_fraction)
        asset = self.capital * Decimal(self.limits.max_per_asset_fraction)
        for other in books:
            if other is target:
                continue
            used = Decimal(other.position.entry.notional) if other.position else _ZERO
            if other.pending:
                used += other.pending.limit_price * other.pending.quantity
            total -= used
            if other.product_id == target.product_id:
                asset -= used
        return min(total, asset)

    def mark(self, equity: Decimal) -> None:
        """Latch loss breakers through the end of the run. Protective exits keep working."""
        self.peak = max(self.peak, equity)
        self.drawdown = max(self.drawdown, (self.peak - equity) / self.peak)
        if self.breaker:
            return
        if self.limits.daily_loss_quote and self.day_open - equity >= Decimal(
            self.limits.daily_loss_quote
        ):
            self.breaker = "daily_loss"
        elif self.limits.max_drawdown_fraction and self.drawdown >= Decimal(
            self.limits.max_drawdown_fraction
        ):
            self.breaker = "drawdown"


def replay_account(
    plan: PortfolioBacktestPlan,
    runs: Sequence[SleeveRun],
    sources: Sequence[tuple[ResearchRunSpecification, StrategyDefinition]],
    datasets: VerifiedCandleReader,
) -> SharedAccountReplay:
    """Re-run all child signals on one chronological grid with shared fees and limits."""
    if plan.replay_limits is None or tuple(run.planned for run in runs) != plan.sleeves:
        raise PortfolioCombinationError("Missing shared limits or mismatched replay sleeves.")
    with localcontext(_SIMULATION_CONTEXT):
        sleeves = [
            _load(plan, run, spec, strategy, datasets)
            for run, (spec, strategy) in zip(runs, sources, strict=True)
        ]
        capital = Decimal(plan.capital_quote)
        budget = _Budget(plan.replay_limits, capital, capital, capital)
        return _run(plan, sleeves, budget)


def _run(
    plan: PortfolioBacktestPlan, sleeves: list[_Sleeve], budget: _Budget
) -> SharedAccountReplay:
    """Advance only sleeves closing at each instant, then mark the whole account."""
    costs = _Costs(
        maker_fee_rate=Decimal(plan.costs.maker_fee_rate),
        taker_fee_rate=Decimal(plan.costs.taker_fee_rate),
        slippage_bps=Decimal(plan.costs.fixed_slippage_bps),
        fill_model=FillModel(Decimal(plan.costs.spread_bps)),
        execution_stress=plan.costs.execution_stress,
        ledger=RollingFees(plan.costs, plan.evaluation_start),
    )
    schedule = plan.costs.volume_fee_schedule
    tally = _Tally(fee_tier_bars=[0] * (1 + len(schedule.tiers) if schedule else 1))
    trades: list[BacktestTrade] = []
    books = tuple(book for sleeve in sleeves for book in sleeve.books.values())
    cash = budget.capital - sum((sleeve.cash for sleeve in sleeves), _ZERO)
    events = merge(*(sleeve.events(plan, i) for i, sleeve in enumerate(sleeves)))
    current_day = plan.evaluation_start.date()
    for instant, group in groupby(events, key=itemgetter(0)):
        costs = costs.at(instant, tally)
        for _, idx, offset in group:
            sleeve = sleeves[idx]
            start = instant - sleeve.bar
            for book in sleeve.books.values():
                sleeve.cash = _advance_book(
                    book,
                    books=sleeve.books,
                    starts_at=start,
                    offset=offset,
                    strategy=sleeve.strategy,
                    costs=costs,
                    cash=sleeve.cash,
                    bar=sleeve.bar,
                    trades=trades,
                    tally=tally,
                    account_room=budget.room(books, book),
                )
            point = _equity_point(
                start, sleeve.cash, tuple(sleeve.books.values()), costs.fill_model, use_open=False
            )
            sleeve.equity = Decimal(point.equity)
        equity = cash + sum((s.equity for s in sleeves), _ZERO)
        budget.mark(equity)
        if budget.breaker:
            for book in books:
                book.pending = None
        if instant.date() != current_day:
            current_day = instant.date()
            budget.day_open = equity

    costs = costs.at(plan.evaluation_end)
    final = cash
    for sleeve in sleeves:
        final += _finish_books(
            sleeve.books,
            ends_at=plan.evaluation_end,
            cash=sleeve.cash,
            costs=costs,
            bar=sleeve.bar,
            trades=trades,
            tally=tally,
        )
    budget.mark(final)
    fees = sum((Decimal(t.entry.fee) + Decimal(t.exit.fee) for t in trades), _ZERO)
    return SharedAccountReplay(
        limits=budget.limits,
        final_equity=canonical_decimal(final),
        total_net_pnl=canonical_decimal(final - budget.capital),
        total_return_fraction=canonical_decimal((final - budget.capital) / budget.capital),
        maximum_drawdown_fraction=canonical_decimal(budget.drawdown),
        trade_count=len(trades),
        total_fees=canonical_decimal(fees),
        breaker=budget.breaker,
        fee_tier_intervals=tuple(tally.fee_tier_bars),
    )
