"""Canonical immutable outputs from the deterministic bar-level simulation engine."""

from __future__ import annotations

from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation
from enum import StrEnum
from hashlib import sha256
import json
import re
from typing import Annotated, Literal, Self

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    field_serializer,
    field_validator,
    model_validator,
)

from thytrader.backtest.research_validity import ResearchValidityLimitCode
from thytrader.evaluation.models import (
    BACKTEST_ENGINE,
    BacktestEngine,
    FingerprintText,
    ResearchRunSpecification,
    UtcDateTime,
    specification_bar_interval,
)
from thytrader.trading.geometry import EntrySkipReason

_RESULT_DECIMAL_PATTERN = re.compile(r"^-?(?:0|[1-9][0-9]*)(?:\.[0-9]+)?$")
_BENCHMARK_FINGERPRINT_PLACEHOLDER = "sha256:" + "0" * 64
_METRICS_FINGERPRINT_PLACEHOLDER = "sha256:" + "0" * 64


def _validate_result_decimal_text(value: str) -> str:
    """Require one canonical finite result decimal within the engine's Decimal64 envelope."""
    if len(value) > 6211 or _RESULT_DECIMAL_PATTERN.fullmatch(value) is None:
        raise ValueError("result decimals must be canonical plain decimal strings")
    try:
        parsed = Decimal(value)
    except InvalidOperation as error:
        raise ValueError("result decimals must be valid") from error
    exponent = parsed.as_tuple().exponent
    if (
        not parsed.is_finite()
        or not isinstance(exponent, int)
        or len(parsed.as_tuple().digits) > 64
        or exponent < -6206
        or parsed.adjusted() > 6144
    ):
        raise ValueError("result decimals must fit the deterministic Decimal envelope")
    if value != _canonical_result_decimal(parsed):
        raise ValueError("result decimals must use canonical plain decimal rendering")
    return value


def _canonical_result_decimal(value: Decimal) -> str:
    """Render a finite Decimal without ambient-context rounding or signed zero."""
    if value.is_zero():
        return "0"
    sign, digits, exponent = value.as_tuple()
    if not isinstance(exponent, int):
        raise TypeError("finite Decimal must have an integer exponent")
    coefficient = "".join(str(digit) for digit in digits)
    if exponent >= 0:
        text = coefficient + "0" * exponent
    else:
        point = len(coefficient) + exponent
        if point > 0:
            text = f"{coefficient[:point]}.{coefficient[point:]}"
        else:
            text = f"0.{('0' * -point)}{coefficient}"
        text = text.rstrip("0").rstrip(".")
    return f"-{'0' if text == '0' else text}" if sign else text


ResultDecimalText = Annotated[
    str,
    Field(strict=True, max_length=6211),
    AfterValidator(_validate_result_decimal_text),
]


class _FrozenBacktestModel(BaseModel):
    """Reject unknown fields and prevent mutation of simulation evidence."""

    model_config = ConfigDict(extra="forbid", frozen=True)


class BacktestFill(_FrozenBacktestModel):
    """One modeled fill using a completed-candle price assumption.

    ``reference_price``, ``executable_side``, and ``spread_cost`` appear only on marketable
    (taker) fills of a run with nonzero ``spread_bps`` stress; maker fills and zero-spread
    runs omit them so the canonical bytes stay minimal.
    """

    candle_starts_at: UtcDateTime
    price: ResultDecimalText
    quantity: ResultDecimalText
    notional: ResultDecimalText
    fee: ResultDecimalText
    fee_rate: ResultDecimalText
    reference_price: ResultDecimalText | None = None
    executable_side: Literal["ask", "bid"] | None = None
    spread_cost: ResultDecimalText | None = None

    @field_validator("candle_starts_at")
    @classmethod
    def require_utc(cls, value: datetime) -> datetime:
        """Require fills to reference timezone-aware UTC candle boundaries."""
        if value.tzinfo is None or value.utcoffset() != timedelta(0):
            raise ValueError("candle_starts_at must be timezone-aware UTC")
        return value

    @field_serializer("candle_starts_at", when_used="json")
    def serialize_timestamp(self, value: datetime) -> str:
        """Render exact UTC timestamps with the canonical Z suffix."""
        return value.isoformat().replace("+00:00", "Z")


BacktestExitReason = Literal[
    "stop_loss", "take_profit", "time_exit", "signal", "evaluation_end", "liquidation", "expiry"
]
"""Why a modeled position closed. ``signal`` is the ``exits.signal_exit`` rule (ADR 0093).

``liquidation`` and ``expiry`` close futures positions only (ADR 0128).
"""


class BacktestExitFill(BacktestFill):
    """One modeled position-closing fill and its deterministic reason."""

    reason: BacktestExitReason


class BacktestTrade(_FrozenBacktestModel):
    """One fully closed modeled trade with exact accounting evidence.

    ``funding`` is the signed funding cash flow of a perp-style futures trade (negative
    when the position paid); it is included in ``net_pnl`` and omitted for every other
    trade, so spot result bytes are unchanged (ADR 0128).
    """

    entry: BacktestFill
    exit: BacktestExitFill
    gross_pnl: ResultDecimalText
    net_pnl: ResultDecimalText
    holding_bars: int = Field(ge=0)
    funding: ResultDecimalText | None = None

    @model_validator(mode="after")
    def require_ordered_fills(self) -> Self:
        """Prevent impossible exits before their corresponding entry fill."""
        if self.exit.candle_starts_at < self.entry.candle_starts_at:
            raise ValueError("trade exit cannot precede entry")
        return self


class EquityPoint(_FrozenBacktestModel):
    """One mark-to-market account value after a deterministic candle transition."""

    candle_starts_at: UtcDateTime
    cash: ResultDecimalText
    base_quantity: ResultDecimalText
    mark_price: ResultDecimalText
    equity: ResultDecimalText

    @field_serializer("candle_starts_at", when_used="json")
    def serialize_timestamp(self, value: datetime) -> str:
        """Render exact UTC timestamps with the canonical Z suffix."""
        return value.isoformat().replace("+00:00", "Z")


class BacktestSummary(_FrozenBacktestModel):
    """Minimal deterministic metrics that do not imply unsupported statistical assumptions."""

    initial_equity: ResultDecimalText
    final_equity: ResultDecimalText
    total_net_pnl: ResultDecimalText
    total_return_fraction: ResultDecimalText
    gross_profit: ResultDecimalText
    gross_loss: ResultDecimalText
    win_rate: ResultDecimalText
    profit_factor: ResultDecimalText | None = None
    average_win: ResultDecimalText | None = None
    average_loss: ResultDecimalText | None = None
    trade_count: int = Field(ge=0)
    winning_trade_count: int = Field(ge=0)
    maximum_drawdown: ResultDecimalText
    maximum_drawdown_fraction: ResultDecimalText
    exposure_bars: int = Field(ge=0)
    evaluation_bars: int = Field(ge=1)
    total_spread_cost: ResultDecimalText | None = None
    validity_limits: tuple[ResearchValidityLimitCode, ...] | None = None
    total_funding: ResultDecimalText | None = None

    @model_validator(mode="after")
    def require_wins_within_trade_count(self) -> Self:
        """Keep count metrics internally coherent."""
        if self.winning_trade_count > self.trade_count:
            raise ValueError("winning_trade_count cannot exceed trade_count")
        return self


class BacktestResult(_FrozenBacktestModel):
    """Canonical full result from one immutable research-run simulation."""

    schema_version: Literal["1.0"]
    engine: BacktestEngine = BACKTEST_ENGINE
    run_fingerprint: FingerprintText
    strategy_fingerprint: FingerprintText
    dataset_fingerprint: FingerprintText
    signal_trace_fingerprint: FingerprintText
    trades: tuple[BacktestTrade, ...]
    equity_curve: tuple[EquityPoint, ...] = Field(min_length=1)
    summary: BacktestSummary


class BacktestEvaluationWindow(_FrozenBacktestModel):
    """Which bars one result evaluated, derived from its run; never part of result bytes.

    ``evaluation_start`` is the first evaluated bar (inclusive) and ``evaluation_end`` the
    exclusive bound whose bar's open liquidates a position still held. A backtest with
    omitted bounds starts after the strategy's own warmup, so two strategies on one dataset
    can cover different windows (BTC-USDC 1d buy-and-hold read 48% with a 60-bar warmup and
    129% with 110). Pin both bounds when comparing strategies (ADR 0094).
    """

    timeframe: str
    evaluation_start: UtcDateTime
    evaluation_end: UtcDateTime
    first_evaluated_bar: UtcDateTime
    last_evaluated_bar: UtcDateTime
    evaluation_bars: int = Field(ge=1)
    warmup_bars: int = Field(ge=1)
    warmup_start: UtcDateTime

    @field_serializer(
        "evaluation_start",
        "evaluation_end",
        "first_evaluated_bar",
        "last_evaluated_bar",
        "warmup_start",
        when_used="json",
    )
    def serialize_timestamp(self, value: datetime) -> str:
        """Render window bounds with the canonical Z suffix."""
        return value.isoformat().replace("+00:00", "Z")


def backtest_evaluation_window(
    specification: ResearchRunSpecification, evaluation_bars: int
) -> BacktestEvaluationWindow:
    """Derive the evaluated window of one result from its verified run specification.

    Args:
        specification: The result's source run.
        evaluation_bars: ``summary.evaluation_bars`` of the result.

    Raises:
        ValueError: When the run's warmup spacing does not name a supported clock.
    """
    interval = specification_bar_interval(specification)
    start = specification.evaluation.starts_at
    return BacktestEvaluationWindow(
        timeframe=interval.value,
        evaluation_start=start,
        evaluation_end=specification.evaluation.ends_at,
        first_evaluated_bar=start,
        last_evaluated_bar=start + interval.duration * (evaluation_bars - 1),
        evaluation_bars=evaluation_bars,
        warmup_bars=specification.warmup.bars,
        warmup_start=specification.warmup.starts_at,
    )


BACKTEST_DIAGNOSTICS_VERSION: Literal["thytrader-backtest-diagnostics-v1"] = (
    "thytrader-backtest-diagnostics-v1"
)


class BacktestGateReason(StrEnum):
    """Why a matched signal could not rest an entry before sizing was attempted."""

    PENDING_ENTRY = "pending_entry"
    COOLDOWN = "cooldown"
    MAX_POSITIONS = "max_positions"
    IN_POSITION = "in_position"
    EXPIRY_WINDOW = "expiry_window"


class BacktestSkipCount(_FrozenBacktestModel):
    """How many matched signals one reason prevented from resting an entry."""

    reason: BacktestGateReason | EntrySkipReason
    count: int = Field(ge=1)


class BacktestExitCount(_FrozenBacktestModel):
    """How many closed trades one exit reason produced (ADR 0093)."""

    reason: BacktestExitReason
    count: int = Field(ge=1)


class BacktestDiagnostics(_FrozenBacktestModel):
    """Bounded per-result entry funnel counters, stored beside (never inside) the result.

    The counters are not part of ``canonical_backtest_result_bytes``, so every result
    fingerprint is unchanged (ADR 0090). Invariants: ``signals_matched`` equals
    ``entries_rested`` plus every ``skipped`` count, and ``entries_rested`` equals
    ``entries_filled + entries_expired + entries_refused_at_fill + entries_unfilled_at_end``.
    ``warmup_bars`` counts evaluation bars whose rule could not evaluate yet; they are not
    matched signals. Counts aggregate every covered product.

    ``exit_reasons`` counts closed trades per exit reason (``stop_loss``, ``take_profit``,
    ``time_exit``, ``signal``, ``evaluation_end``, and for futures ``liquidation`` and
    ``expiry``) in lexicographic order; their sum is the
    result's trade count. It is None on diagnostics recorded before ADR 0093, which never
    counted exits.
    """

    diagnostics_version: Literal["thytrader-backtest-diagnostics-v1"] = BACKTEST_DIAGNOSTICS_VERSION
    signals_matched: int = Field(ge=0)
    no_trade_entries_waited: int = Field(default=0, ge=0, exclude_if=lambda value: value == 0)
    fee_tier_bars: tuple[int, ...] = Field(
        default=(), max_length=65, exclude_if=lambda value: not value
    )
    entries_rested: int = Field(ge=0)
    entries_filled: int = Field(ge=0)
    entries_expired: int = Field(ge=0)
    entries_repriced: int = Field(ge=0)
    entries_refused_at_fill: int = Field(ge=0)
    entries_unfilled_at_end: int = Field(ge=0)
    entries_size_capped: int = Field(ge=0)
    warmup_bars: int = Field(ge=0)
    skipped: tuple[BacktestSkipCount, ...] = Field(default=(), max_length=32)
    exit_reasons: tuple[BacktestExitCount, ...] | None = Field(default=None, max_length=8)

    @model_validator(mode="after")
    def require_unique_exit_reasons(self) -> Self:
        """Count each exit reason at most once."""
        exits = self.exit_reasons or ()
        if len({item.reason for item in exits}) != len(exits):
            raise ValueError("exit_reasons must be unique")
        return self

    @model_validator(mode="after")
    def require_coherent_funnel(self) -> Self:
        """Keep the funnel internally consistent so a zero-trade result explains itself."""
        skipped = sum(item.count for item in self.skipped)
        if self.signals_matched != self.entries_rested + skipped:
            raise ValueError("signals_matched must equal entries_rested plus skipped counts")
        settled = (
            self.entries_filled
            + self.entries_expired
            + self.entries_refused_at_fill
            + self.entries_unfilled_at_end
        )
        if self.entries_rested != settled:
            raise ValueError("entries_rested must equal filled, expired, refused, and unfilled")
        if len({item.reason for item in self.skipped}) != len(self.skipped):
            raise ValueError("skipped reasons must be unique")
        return self


def canonical_backtest_diagnostics_bytes(diagnostics: BacktestDiagnostics) -> bytes:
    """Encode diagnostics as sorted compact JSON for storage beside the canonical result."""
    validated = BacktestDiagnostics.model_validate(diagnostics.model_dump(mode="python"))
    return json.dumps(
        validated.model_dump(mode="json"),
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    ).encode("utf-8")


class BacktestBenchmark(_FrozenBacktestModel):
    """Derived buy-and-hold comparison using the exact verified run and dataset contract."""

    benchmark_contract_version: Literal["thytrader-buy-and-hold-v1"]
    benchmark_fingerprint: FingerprintText = _BENCHMARK_FINGERPRINT_PLACEHOLDER
    result_fingerprint: FingerprintText
    run_fingerprint: FingerprintText
    dataset_fingerprint: FingerprintText
    engine: BacktestEngine = BACKTEST_ENGINE
    entry_candle_starts_at: UtcDateTime
    exit_candle_starts_at: UtcDateTime
    entry_price: ResultDecimalText
    exit_price: ResultDecimalText
    initial_equity: ResultDecimalText
    final_equity: ResultDecimalText
    total_net_pnl: ResultDecimalText
    total_return_fraction: ResultDecimalText
    total_fees: ResultDecimalText
    total_spread_cost: ResultDecimalText | None = None
    maximum_drawdown: ResultDecimalText
    maximum_drawdown_fraction: ResultDecimalText
    evaluation_bars: int = Field(ge=1)

    @field_validator("entry_candle_starts_at", "exit_candle_starts_at")
    @classmethod
    def require_utc(cls, value: datetime) -> datetime:
        """Require benchmark boundaries to be timezone-aware UTC timestamps."""
        if value.tzinfo is None or value.utcoffset() != timedelta(0):
            raise ValueError("benchmark candle boundaries must be timezone-aware UTC")
        return value

    @field_serializer("entry_candle_starts_at", "exit_candle_starts_at", when_used="json")
    def serialize_timestamp(self, value: datetime) -> str:
        """Render benchmark boundaries with the canonical Z suffix."""
        return value.isoformat().replace("+00:00", "Z")

    @model_validator(mode="after")
    def require_canonical_fingerprint(self) -> Self:
        """Bind derived evidence to every field in its canonical payload."""
        expected = _backtest_benchmark_fingerprint_for_model(self)
        if self.benchmark_fingerprint == _BENCHMARK_FINGERPRINT_PLACEHOLDER:
            object.__setattr__(self, "benchmark_fingerprint", expected)
        elif self.benchmark_fingerprint != expected:
            raise ValueError("benchmark fingerprint does not match its canonical evidence")
        return self


class BacktestPerformanceMetrics(_FrozenBacktestModel):
    """Derived ratio metrics from one immutable equity curve and trade ledger.

    ``exposure_fraction`` is average simultaneous positions (position-bars over
    evaluation bars) and may exceed 1. ``time_in_market_fraction`` is the share of
    bars with any open position, omitted when it equals ``exposure_fraction``.
    ``buy_and_hold_product_id`` names the flat-endpoint gross mark when several
    products are covered. Absent optional fields stay out of the metrics fingerprint.
    """

    metrics_contract_version: Literal["thytrader-performance-metrics-v1"]
    metrics_fingerprint: FingerprintText = _METRICS_FINGERPRINT_PLACEHOLDER
    result_fingerprint: FingerprintText
    run_fingerprint: FingerprintText
    engine: BacktestEngine = BACKTEST_ENGINE
    risk_free_rate: ResultDecimalText
    annualization: Literal["equity_curve_bar_clock"]
    bar_seconds: ResultDecimalText | None = None
    bars_per_year: ResultDecimalText | None = None
    sharpe: ResultDecimalText | None = None
    sortino: ResultDecimalText | None = None
    calmar: ResultDecimalText | None = None
    sqn: ResultDecimalText | None = None
    cagr: ResultDecimalText | None = None
    annualized_volatility: ResultDecimalText | None = None
    max_consecutive_losses: int = Field(ge=0)
    exposure_fraction: ResultDecimalText
    time_in_market_fraction: ResultDecimalText | None = Field(
        default=None,
        exclude_if=lambda value: value is None,
    )
    buy_and_hold_return_fraction: ResultDecimalText | None = None
    buy_and_hold_product_id: str | None = Field(
        default=None,
        min_length=1,
        max_length=64,
        exclude_if=lambda value: value is None,
    )

    @model_validator(mode="after")
    def require_canonical_fingerprint(self) -> Self:
        """Bind derived metrics to every field in their canonical payload."""
        expected = _backtest_metrics_fingerprint_for_model(self)
        if self.metrics_fingerprint == _METRICS_FINGERPRINT_PLACEHOLDER:
            object.__setattr__(self, "metrics_fingerprint", expected)
        elif self.metrics_fingerprint != expected:
            raise ValueError("metrics fingerprint does not match its canonical evidence")
        return self


def canonical_backtest_result_bytes(result: BacktestResult) -> bytes:
    """Revalidate and encode a result as sorted compact canonical UTF-8 JSON."""
    validated = BacktestResult.model_validate(result.model_dump(mode="python"))
    return json.dumps(
        validated.model_dump(mode="json", exclude_none=True),
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    ).encode("utf-8")


def backtest_result_fingerprint(result: BacktestResult) -> str:
    """Return the SHA-256 content identity of one canonical simulation result."""
    return f"sha256:{sha256(canonical_backtest_result_bytes(result)).hexdigest()}"


def canonical_backtest_benchmark_bytes(benchmark: BacktestBenchmark) -> bytes:
    """Revalidate and encode derived benchmark evidence without its self-identity field."""
    validated = BacktestBenchmark.model_validate(benchmark.model_dump(mode="python"))
    return _backtest_benchmark_payload_bytes(validated)


def backtest_benchmark_fingerprint(benchmark: BacktestBenchmark) -> str:
    """Return the SHA-256 identity of one canonical derived benchmark payload."""
    return f"sha256:{sha256(canonical_backtest_benchmark_bytes(benchmark)).hexdigest()}"


def _backtest_benchmark_fingerprint_for_model(benchmark: BacktestBenchmark) -> str:
    """Calculate a benchmark identity without recursively revalidating the model."""
    return f"sha256:{sha256(_backtest_benchmark_payload_bytes(benchmark)).hexdigest()}"


def _backtest_benchmark_payload_bytes(benchmark: BacktestBenchmark) -> bytes:
    """Encode every derived benchmark field except the fingerprint that identifies them."""
    return json.dumps(
        benchmark.model_dump(
            mode="json",
            exclude={"benchmark_fingerprint"},
            exclude_none=True,
        ),
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    ).encode("utf-8")


def _backtest_metrics_fingerprint_for_model(metrics: BacktestPerformanceMetrics) -> str:
    """Calculate a metrics identity without recursively revalidating the model."""
    return f"sha256:{sha256(_backtest_metrics_payload_bytes(metrics)).hexdigest()}"


def _backtest_metrics_payload_bytes(metrics: BacktestPerformanceMetrics) -> bytes:
    """Encode every derived metrics field except the fingerprint that identifies them."""
    return json.dumps(
        metrics.model_dump(
            mode="json",
            exclude={"metrics_fingerprint"},
            exclude_none=True,
        ),
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    ).encode("utf-8")
