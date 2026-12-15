"""Operator report models for market data, products, the data catalog, and indicators.

Covers candle freshness, the enabled spot product catalog, local dataset coverage,
and the implemented indicator catalog.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Literal

from pydantic import Field

from thytrader.market_data.models import DATASET_TIMEFRAMES, DatasetTimeframe
from thytrader.operator.models import OperatorEnvelope, _FrozenModel
from thytrader.strategies.indicator_spec_model import ParameterKind


class MarketDataPayload(_FrozenModel):
    """Durable ingestion coverage for one product and dataset timeframe."""

    product_id: str
    provider: str | None
    timeframe: DatasetTimeframe = "1h"
    worker_status: str | None
    complete: bool | None
    freshness_status: str
    newest_candle_at: datetime | None
    age_seconds: int | None
    gap_count: int | None
    missing_intervals: int | None
    expected_candle_count: int | None
    received_candle_count: int | None
    content_fingerprint: str | None
    covered_starts_at: datetime | None
    covered_ends_at: datetime | None


class MarketDataReport(OperatorEnvelope):
    """Market-data freshness, gaps, and verified coverage."""

    report_kind: Literal["market_data"] = "market_data"
    payload: MarketDataPayload


class ProductSummary(_FrozenModel):
    """One enabled spot product from the current catalog, with its order constraints.

    Increments and minimum sizes are exact decimal strings straight from the venue
    catalog: an order quantity must be a multiple of ``base_increment`` and at least
    ``base_min_size``, a limit price a multiple of ``price_increment``, and a quote
    notional at least ``quote_min_size``. ``status`` is the venue status text
    (``online`` when trading normally; ``null`` when not reported) and ``alias`` names
    the product whose order book this one shares (``null`` for a standalone book).
    """

    product_id: str
    base_currency: str
    quote_currency: str
    trading_enabled: bool
    status: str | None
    alias: str | None
    price_increment: str
    base_increment: str
    quote_increment: str
    base_min_size: str
    quote_min_size: str


ProductsKind = Literal["spot", "future", "all"]


class FuturesProductSummary(_FrozenModel):
    """One Coinbase CFM futures contract from the read-only listing (ADR 0126).

    ``orderable`` is always false in the catalog. Eligible contracts can trade through
    a separately authorized, standalone futures strategy (ADR 0134).
    ``base_increment`` and ``base_min_size`` are in contracts; ``contract_size`` is the
    ``underlying`` quantity per contract. ``underlying`` is the venue's
    ``contract_root_unit`` (``BIP`` is BTC), never the id prefix. ``expires_at`` is null for
    a perp, whose ``venue_expiry_at`` is a far-future sentinel; ``listed_expiry`` is the day
    in the id. Margin rates are fractions of notional; ``funding_rate`` is per
    ``funding_interval_seconds`` (longs pay when positive). ``null`` means unlisted (unknown),
    never zero.
    """

    product_id: str
    kind: Literal["dated_future", "perpetual_future"]
    contract_code: str
    underlying: str
    settlement_currency: Literal["USD"]
    contract_size: str
    price_increment: str
    base_increment: str
    base_min_size: str
    expires_at: datetime | None
    venue_expiry_at: datetime
    listed_expiry: date
    twenty_four_by_seven: bool
    trading_enabled: bool
    intraday_long_margin_rate: str | None
    intraday_short_margin_rate: str | None
    overnight_long_margin_rate: str | None
    overnight_short_margin_rate: str | None
    funding_interval_seconds: int | None
    funding_rate: str | None
    funding_time: datetime | None
    session_open: bool | None
    session_state: str | None
    maintenance_starts_at: datetime | None
    maintenance_ends_at: datetime | None
    asset_type: str | None
    display_name: str | None
    orderable: Literal[False] = False


class ProductsPayload(_FrozenModel):
    """Coinbase or demo spot products, and with ``--kind`` the read-only futures listing.

    The four futures fields are omitted from the JSON unless ``kind`` is ``future`` or
    ``all``, so the default spot payload keeps its exact bytes (ADR 0126). With ``kind:
    future`` the spot ``products`` list is empty and the spot catalog is not read.
    """

    provider: str
    products: tuple[ProductSummary, ...]
    catalog_fingerprint: str | None = None
    catalog_observed_at: datetime | None = None
    kind: Literal["future", "all"] | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    futures: tuple[FuturesProductSummary, ...] | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    futures_catalog_fingerprint: str | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    futures_catalog_observed_at: datetime | None = Field(
        default=None, exclude_if=lambda value: value is None
    )


class ProductsReport(OperatorEnvelope):
    """Read-only USD spot catalog without secrets."""

    report_kind: Literal["products"] = "products"
    payload: ProductsPayload


class DatasetCoverageRow(_FrozenModel):
    """Local verified coverage plus watchlist and worker facts for one target.

    For a watched target, ``complete`` means the verified series spans the watch
    lookback (``watch_complete``); ``island_complete`` keeps the dataset-level fact. A
    two-minute dataset for a 90-day watch is not complete. Coverage is reported as
    ``watch_covered_candle_count`` of ``watch_expected_candle_count`` bars (with
    ``watch_coverage_ratio``). ``watch_sparsity`` is ``gapped`` when ``watch_complete``
    is false, even if the published island itself has zero gaps. ``watch_status``
    restates ``watch_complete`` as an operator noun so ``worker_status=succeeded``
    (latest chunk only) cannot be misread as a finished backfill.
    ``history_floor_at`` is set only when the listing search found no provider candle
    before the island (the market had not traded yet): coverage legitimately starts
    there and the watch counts as complete from that floor.
    ``synthetic_no_trade_intervals`` counts the flat zero-volume bars published for
    confirmed no-trade intervals (ADR 0095).
    """

    provider: str | None
    product_id: str
    timeframe: DatasetTimeframe
    watched: bool
    lookback_hours: int | None
    worker_status: str | None
    failure_code: str | None = None
    failure_message: str | None = None
    watch_complete: bool | None = None
    complete: bool | None
    freshness_status: str
    covered_starts_at: datetime | None
    covered_ends_at: datetime | None
    expected_candle_count: int | None
    received_candle_count: int | None
    gap_count: int | None
    missing_intervals: int | None
    content_fingerprint: str | None
    sparsity: Literal["none", "unknown", "gapped"]
    watch_sparsity: Literal["none", "unknown", "gapped"] | None = None
    watch_expected_candle_count: int | None = None
    watch_status: Literal["complete", "backfilling", "unknown"] | None = None
    history_floor_at: datetime | None = None
    island_complete: bool | None = None
    watch_covered_candle_count: int | None = None
    watch_coverage_ratio: float | None = None
    synthetic_no_trade_intervals: int | None = None


class DataCatalogPayload(_FrozenModel):
    """Agent-visible dataset catalog for Coinbase-listed complete-only coverage."""

    datasets: tuple[DatasetCoverageRow, ...]
    supported_timeframes: tuple[DatasetTimeframe, ...] = DATASET_TIMEFRAMES


class DataCatalogReport(OperatorEnvelope):
    """Local Parquet coverage joined with watchlist and worker state."""

    report_kind: Literal["data_catalog"] = "data_catalog"
    payload: DataCatalogPayload


class IndicatorParameterEntry(_FrozenModel):
    """One declared indicator parameter: bounds, builder default, and one-line help.

    Integer bounds/defaults are JSON numbers; decimal ones are canonical decimal
    strings. ``null`` bounds are unbounded. ``exclusive_minimum`` marks decimals that
    must be strictly greater than ``minimum``. ``optional`` parameters are omitted
    from documents unless set, and their ``default`` is ``null``.
    """

    name: str
    label: str
    value_type: Literal["integer", "decimal"]
    minimum: int | str | None
    maximum: int | str | None
    exclusive_minimum: bool = False
    default: int | str | None
    optional: bool = False
    help: str


class IndicatorCatalogEntry(_FrozenModel):
    """One implemented indicator kind and its canonical input/parameter shape.

    ``parameter_kind``, ``period_min``/``period_max`` (the integer-parameter bounds),
    and ``outputs`` keep their historical meaning; ``parameters`` is the complete,
    authoritative parameter list.
    """

    kind: str
    label: str
    category: Literal["trend", "momentum", "volatility", "volume", "statistical", "price"]
    summary: str
    inputs: tuple[str, ...]
    input_mode: Literal["configurable", "locked", "none"]
    default_input: str | tuple[str, ...] | None
    parameter_kind: ParameterKind = "period"
    period_min: int | None = None
    period_max: int | None = None
    parameters: tuple[IndicatorParameterEntry, ...] = ()
    constraints: tuple[str, ...] = ()
    outputs: tuple[str, ...] = ()
    warmup: str
    default_warmup_bars: int = Field(ge=1)
    convergence: Literal["exact", "recursive"] = Field(
        description=(
            "``recursive`` kinds start from a seed that decays over many bars, so they need "
            "more history than their first value to converge (ADR 0140); ``exact`` kinds are "
            "fixed windows that are settled at their first value."
        )
    )
    default_convergence_warmup_bars: int = Field(
        ge=1,
        description=(
            "Closed bars before the seed's weight is at most 1e-3 at the default parameters: the "
            "warmup a strategy under the convergence policy declares for this kind."
        ),
    )
    anchor_sensitive: bool = Field(
        description=(
            "Some state (Supertrend direction, Parabolic SAR trend, OBV and A/D levels) depends "
            "on where the series starts for any warmup; OBV/A-D crossovers with their own "
            "signal line are not affected."
        )
    )
    supports_timeframe: bool
    supports_offset: bool
    supports_source: bool = Field(
        description=(
            "Whether the kind may read a reference instrument with `source` (ADR 0096); "
            "false only for constant."
        )
    )


class IndicatorsPayload(_FrozenModel):
    """Implemented indicator registry. Listed kinds are the only legal catalog."""

    indicators: tuple[IndicatorCatalogEntry, ...]


class IndicatorsReport(OperatorEnvelope):
    """Read-only list of strategy indicators the engine actually implements."""

    report_kind: Literal["indicators"] = "indicators"
    payload: IndicatorsPayload
