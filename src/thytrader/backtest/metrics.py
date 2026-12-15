"""Derived ratio metrics from an immutable backtest equity curve and trades.

These numbers are a versioned view of an existing result. They are not part of
the canonical simulation ledger and must not change result fingerprints.

Formulas (risk-free rate 0):

- Bar returns are ``equity[i] / equity[i-1] - 1`` on consecutive equity points.
- A non-positive equity mark makes return-based ratios and growth undefined.
- Annualization uses the median positive equity-curve timestamp delta as the bar
  clock: ``bars_per_year = 365 * 24 * 3600 / bar_seconds``.
- Sharpe = mean(r) / sample_std(r) * sqrt(bars_per_year). Undefined when the
  sample std is 0 and mean is not 0.
- Sortino uses the sample std of strictly negative bar returns.
- CAGR = (final/initial) ** (1/years) - 1 with years from first-to-last equity
  timestamp over a 365-day year.
- Calmar = CAGR / abs(maximum_drawdown_fraction).
- SQN = sqrt(n) * mean(R) / sample_std(R) where R is trade net_pnl / initial equity.
- Buy-and-hold return is last_mark / first_mark - 1 (gross, no fees). Both equity
  endpoints are flat, so the mark is the lexicographic first covered product. One
  known product stays unlabeled. Several products label that symbol. An unnamed
  multi-product mark omits the comparison.
- ``exposure_fraction`` is position-bars / evaluation bars (average simultaneous
  positions; it can exceed 1). ``time_in_market_fraction`` is the share of evaluation
  bars with any position, and is present only when that share differs.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from itertools import pairwise
from statistics import median
from typing import TYPE_CHECKING

from thytrader.backtest.models import BacktestPerformanceMetrics, backtest_result_fingerprint
from thytrader.decimal_text import canonical_decimal

if TYPE_CHECKING:
    from collections.abc import Sequence
    from datetime import datetime

    from thytrader.backtest.models import BacktestResult, BacktestTrade, EquityPoint

_SECONDS_PER_YEAR = Decimal("31536000")
_ZERO = Decimal("0")


@dataclass(frozen=True, slots=True)
class SeriesRatioMetrics:
    """Ratio metrics of one timestamped equity series under the v1 formulas (rf = 0)."""

    bar_seconds: Decimal | None
    bars_per_year: Decimal | None
    sharpe: Decimal | None
    sortino: Decimal | None
    calmar: Decimal | None
    cagr: Decimal | None
    annualized_volatility: Decimal | None


def series_ratio_metrics(
    points: Sequence[tuple[datetime, Decimal]],
    *,
    maximum_drawdown_fraction: Decimal,
) -> SeriesRatioMetrics:
    """Apply the ``thytrader-performance-metrics-v1`` ratio formulas to any equity series.

    Used for curves that are not one backtest result (the combined portfolio curve). The
    formulas match :func:`compute_performance_metrics`: returns between consecutive points,
    the median positive timestamp delta as the bar clock, sample standard deviations, CAGR
    from first-to-last timestamps over a 365-day year, and Calmar = CAGR / drawdown.
    """
    values = tuple(value for _instant, value in points)
    returns = _bar_returns(values)
    deltas = [
        (current - previous).total_seconds()
        for (previous, _left), (current, _right) in pairwise(points)
        if current > previous
    ]
    bar_seconds = Decimal(str(median(deltas))) if deltas else None
    bars_per_year = (
        None if bar_seconds is None or bar_seconds <= 0 else _SECONDS_PER_YEAR / bar_seconds
    )
    mean_r = _mean(returns)
    std_r = _sample_std(returns)
    downside = tuple(item for item in returns if item < 0)
    cagr = _series_cagr(points) if returns else None
    return SeriesRatioMetrics(
        bar_seconds=bar_seconds,
        bars_per_year=bars_per_year,
        sharpe=_annualized_ratio(mean_r, std_r, bars_per_year),
        sortino=_annualized_ratio(mean_r, _sample_std(downside), bars_per_year),
        calmar=_calmar(cagr, maximum_drawdown_fraction),
        cagr=cagr,
        annualized_volatility=_annualized_vol(std_r, bars_per_year),
    )


def _series_cagr(points: Sequence[tuple[datetime, Decimal]]) -> Decimal | None:
    """Compound annual growth from the first to the last point of one series."""
    if len(points) < 2:
        return None
    first_at, initial = points[0]
    last_at, final = points[-1]
    if initial <= 0 or final <= 0:
        return None
    years = Decimal(str((last_at - first_at).total_seconds())) / _SECONDS_PER_YEAR
    if years <= 0:
        return None
    return (final / initial) ** (Decimal("1") / years) - 1


def compute_performance_metrics(
    result: BacktestResult,
    *,
    covered_product_ids: Sequence[str] | None = None,
) -> BacktestPerformanceMetrics:
    """Compute thytrader-performance-metrics-v1 from one reverified result.

    ``covered_product_ids`` is the full covered set when the caller knows it. ``None``
    keeps the historical unlabeled gross comparison unless the curve itself shows an
    unlabeled multi-product mark. One id stays unlabeled. Several ids label the
    lexicographic first symbol. An empty set omits the comparison.
    """
    returns = _bar_returns(tuple(Decimal(point.equity) for point in result.equity_curve))
    bar_seconds = _median_bar_seconds(result.equity_curve)
    bars_per_year = (
        None if bar_seconds is None or bar_seconds <= 0 else _SECONDS_PER_YEAR / bar_seconds
    )
    mean_r = _mean(returns)
    std_r = _sample_std(returns)
    downside = tuple(item for item in returns if item < 0)
    initial = Decimal(result.summary.initial_equity)
    cagr = _cagr(result) if returns else None
    drawdown = Decimal(result.summary.maximum_drawdown_fraction)
    trade_returns = (
        tuple(Decimal(trade.net_pnl) / initial for trade in result.trades) if initial else ()
    )
    buy_hold, benchmark_symbol = _gross_buy_and_hold(result, covered_product_ids)
    return BacktestPerformanceMetrics(
        metrics_contract_version="thytrader-performance-metrics-v1",
        result_fingerprint=backtest_result_fingerprint(result),
        run_fingerprint=result.run_fingerprint,
        engine=result.engine,
        risk_free_rate="0",
        annualization="equity_curve_bar_clock",
        bar_seconds=_optional_decimal(bar_seconds),
        bars_per_year=_optional_decimal(bars_per_year),
        sharpe=_optional_decimal(_annualized_ratio(mean_r, std_r, bars_per_year)),
        sortino=_optional_decimal(_annualized_ratio(mean_r, _sample_std(downside), bars_per_year)),
        calmar=_optional_decimal(_calmar(cagr, drawdown)),
        sqn=_optional_decimal(_sqn(trade_returns)),
        cagr=_optional_decimal(cagr),
        annualized_volatility=_optional_decimal(_annualized_vol(std_r, bars_per_year)),
        max_consecutive_losses=_max_consecutive_losses(result.trades),
        exposure_fraction=canonical_decimal(
            Decimal(result.summary.exposure_bars) / Decimal(result.summary.evaluation_bars)
        ),
        time_in_market_fraction=_optional_decimal(_time_in_market_fraction(result)),
        buy_and_hold_return_fraction=_optional_decimal(buy_hold),
        buy_and_hold_product_id=benchmark_symbol,
    )


def _gross_buy_and_hold(
    result: BacktestResult,
    covered_product_ids: Sequence[str] | None,
) -> tuple[Decimal | None, str | None]:
    """Return the gross endpoint fraction and the symbol those flat marks use."""
    first_mark = Decimal(result.equity_curve[0].mark_price)
    last_mark = Decimal(result.equity_curve[-1].mark_price)
    if first_mark == 0:
        return None, None
    fraction = last_mark / first_mark - 1
    if covered_product_ids is not None:
        symbols = tuple(dict.fromkeys(symbol for symbol in covered_product_ids if symbol))
        if not symbols:
            return None, None
        if len(symbols) == 1:
            return fraction, None
        return fraction, min(symbols)
    if _unlabeled_multi_product_mark(result):
        return None, None
    return fraction, None


def _unlabeled_multi_product_mark(result: BacktestResult) -> bool:
    """True when inventory is marked while base quantity is flat.

    One open product records its quantity. Several open products record quantity 0
    and still add inventory to equity, and both endpoints use the lexicographic
    first symbol. That mark is not a named benchmark.
    """
    for point in result.equity_curve:
        if Decimal(point.base_quantity) == 0 and Decimal(point.equity) != Decimal(point.cash):
            return True
    return False


def _time_in_market_fraction(result: BacktestResult) -> Decimal | None:
    """Share of evaluation bars with any position, when it differs from exposure.

    ``exposure_fraction`` sums holding bars, so overlapping positions count more than
    once. This is the union of those bars. It is omitted when the two figures match,
    which leaves the historical metrics payload unchanged.
    """
    bars = result.summary.evaluation_bars
    if bars <= 0 or not result.trades:
        return None
    # End-exclusive intervals, with a minimum one bar for a same-bar stop.
    # Count the union without expanding a long hold into one object per bar.
    index = {point.candle_starts_at: i for i, point in enumerate(result.equity_curve)}
    end = occupied = 0
    for trade in sorted(result.trades, key=lambda trade: trade.entry.candle_starts_at):
        start = index.get(trade.entry.candle_starts_at)
        if start is None:
            return None
        until = min(bars, start + max(1, trade.holding_bars))
        occupied += max(0, until - max(start, end))
        end = max(end, until)
    if occupied == result.summary.exposure_bars:
        return None
    return Decimal(occupied) / bars


def _bar_returns(values: tuple[Decimal, ...]) -> tuple[Decimal, ...]:
    """Withhold percentage ratios across insolvency, where returns reverse sign."""
    if any(value <= 0 for value in values):
        return ()
    return tuple(current / previous - 1 for previous, current in pairwise(values))


def _median_bar_seconds(curve: tuple[EquityPoint, ...]) -> Decimal | None:
    """Return the median positive timestamp delta on the equity curve."""
    deltas = [
        (current.candle_starts_at - previous.candle_starts_at).total_seconds()
        for previous, current in pairwise(curve)
        if current.candle_starts_at > previous.candle_starts_at
    ]
    if not deltas:
        return None
    return Decimal(str(median(deltas)))


def _mean(values: tuple[Decimal, ...]) -> Decimal | None:
    """Return the arithmetic mean, or None when empty."""
    if not values:
        return None
    return sum(values, start=_ZERO) / Decimal(len(values))


def _sample_std(values: tuple[Decimal, ...]) -> Decimal | None:
    """Return Bessel-corrected sample standard deviation."""
    if len(values) < 2:
        return None
    mean = _mean(values)
    if mean is None:
        return None
    variance = sum((item - mean) ** 2 for item in values) / Decimal(len(values) - 1)
    return variance.sqrt()


def _annualized_ratio(
    mean: Decimal | None,
    std: Decimal | None,
    bars_per_year: Decimal | None,
) -> Decimal | None:
    """Annualize mean/std at rf=0, or 0 when both mean and std are 0."""
    if mean is None or std is None or bars_per_year is None:
        return None
    if std == 0:
        return _ZERO if mean == 0 else None
    return (mean / std) * bars_per_year.sqrt()


def _annualized_vol(std: Decimal | None, bars_per_year: Decimal | None) -> Decimal | None:
    """Annualize bar-return volatility."""
    if std is None or bars_per_year is None:
        return None
    return std * bars_per_year.sqrt()


def _cagr(result: BacktestResult) -> Decimal | None:
    """Compound annual growth from first-to-last equity timestamps."""
    initial = Decimal(result.summary.initial_equity)
    final = Decimal(result.summary.final_equity)
    if initial <= 0 or final <= 0:
        return None
    elapsed = result.equity_curve[-1].candle_starts_at - result.equity_curve[0].candle_starts_at
    years = Decimal(str(elapsed.total_seconds())) / _SECONDS_PER_YEAR
    if years <= 0:
        return None
    return (final / initial) ** (Decimal("1") / years) - 1


def _calmar(cagr: Decimal | None, drawdown_fraction: Decimal) -> Decimal | None:
    """CAGR divided by absolute maximum drawdown fraction."""
    if cagr is None or drawdown_fraction <= 0:
        return None
    return cagr / drawdown_fraction


def _sqn(trade_returns: tuple[Decimal, ...]) -> Decimal | None:
    """Van Tharp SQN from per-trade return fractions."""
    std = _sample_std(trade_returns)
    mean = _mean(trade_returns)
    if mean is None or std is None or std == 0:
        return None
    return Decimal(len(trade_returns)).sqrt() * mean / std


def _max_consecutive_losses(trades: tuple[BacktestTrade, ...]) -> int:
    """Longest run of closed trades with negative net PnL."""
    streak = 0
    longest = 0
    for trade in trades:
        if Decimal(trade.net_pnl) < 0:
            streak += 1
            longest = max(longest, streak)
        else:
            streak = 0
    return longest


def _optional_decimal(value: Decimal | None) -> str | None:
    """Canonicalize a finite metric or omit it when undefined."""
    if value is None:
        return None
    return canonical_decimal(value)
