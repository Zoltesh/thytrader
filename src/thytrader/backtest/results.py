"""Read-only contracts for immutable deterministic backtest results."""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol, runtime_checkable

if TYPE_CHECKING:
    from datetime import datetime
    from uuid import UUID

    from thytrader.backtest.models import (
        BacktestDiagnostics,
        BacktestEvaluationWindow,
        BacktestResult,
        BacktestSummary,
    )
    from thytrader.evaluation.models import ResearchRunSpecification


class BacktestResultUnavailableError(RuntimeError):
    """Signal that durable backtest-result storage is disabled or unreachable."""


class BacktestResultNotFoundError(LookupError):
    """Signal that one requested immutable result identity does not exist."""


class BacktestResultIntegrityError(RuntimeError):
    """Signal that a stored result failed canonical or source verification."""


class BacktestResultSummaryView:
    """One newest-first discovery row projected without the full trade ledger.

    The summary metrics are read from the canonical document's immutable
    ``summary`` block. Identity fields come from the indexed row columns so a
    list query never materializes a complete trade ledger or equity curve.
    ``window`` is derived from the source run when the store can join it (ADR 0094).
    """

    __slots__ = (
        "dataset_fingerprint",
        "published_at",
        "result_fingerprint",
        "run_fingerprint",
        "strategy_fingerprint",
        "strategy_id",
        "summary",
        "window",
    )

    def __init__(
        self,
        *,
        result_fingerprint: str,
        run_fingerprint: str,
        strategy_fingerprint: str,
        dataset_fingerprint: str,
        published_at: datetime,
        summary: BacktestSummary,
        strategy_id: str | None = None,
        window: BacktestEvaluationWindow | None = None,
    ) -> None:
        """Bind one verified identity row to its immutable summary block."""
        self.result_fingerprint = result_fingerprint
        self.run_fingerprint = run_fingerprint
        self.strategy_fingerprint = strategy_fingerprint
        self.dataset_fingerprint = dataset_fingerprint
        self.published_at = published_at
        self.summary = summary
        self.strategy_id = strategy_id
        self.window = window


@runtime_checkable
class BacktestResultReader(Protocol):
    """Read immutable backtest results without granting any mutation authority."""

    async def list_summaries(
        self,
        *,
        run_fingerprint: str | None = None,
        strategy_fingerprint: str | None = None,
        dataset_fingerprint: str | None = None,
        strategy_id: UUID | None = None,
        limit: int,
        offset: int,
    ) -> tuple[BacktestResultSummaryView, ...]:
        """Return bounded newest-first summary rows, filtered by at most one source."""
        ...

    async def load(self, result_fingerprint: str) -> BacktestResult:
        """Load and fully reverify one immutable result by its content identity."""
        ...


@runtime_checkable
class BacktestSourceSpecificationReader(Protocol):
    """Optional store capability: the verified research run behind one result."""

    async def load_source_specification(self, result: BacktestResult) -> ResearchRunSpecification:
        """Return the verified source run for one loaded result."""
        ...


@runtime_checkable
class BacktestDiagnosticsReader(Protocol):
    """Optional store capability: entry-funnel counters stored beside a result (ADR 0090)."""

    async def load_diagnostics(self, result_fingerprint: str) -> BacktestDiagnostics | None:
        """Return stored diagnostics, or None when the result never recorded them."""
        ...


class DisabledBacktestResultStore:
    """Fail-closed read boundary used when durable result storage is unconfigured."""

    async def list_summaries(
        self,
        *,
        run_fingerprint: str | None = None,
        strategy_fingerprint: str | None = None,
        dataset_fingerprint: str | None = None,
        strategy_id: UUID | None = None,
        limit: int,
        offset: int,
    ) -> tuple[BacktestResultSummaryView, ...]:
        """Reject discovery so disabled persistence never looks like empty results."""
        del run_fingerprint, strategy_fingerprint, dataset_fingerprint, strategy_id, limit, offset
        raise BacktestResultUnavailableError("Backtest results are unavailable.")

    async def load(self, result_fingerprint: str) -> BacktestResult:
        """Reject inspection so disabled persistence never fabricates a result."""
        del result_fingerprint
        raise BacktestResultUnavailableError("Backtest results are unavailable.")


@runtime_checkable
class _PrimaryProductReader(Protocol):
    """Optional ability to verify a spot product from its immutable candle manifest."""

    async def primary_product_id(self, dataset_fingerprint: str) -> str:
        """Resolve the primary instrument for a multi-product run."""
        ...


async def benchmark_products(
    store: object, specification: ResearchRunSpecification
) -> tuple[str, ...] | None:
    """Identify multi-market endpoints or suppress the gross return if unprovable."""
    extras = specification.additional_instrument_datasets
    if not extras:
        return None
    if not isinstance(store, _PrimaryProductReader):
        return ()
    try:
        primary = await store.primary_product_id(specification.dataset_fingerprint)
    except Exception:  # noqa: BLE001 - missing advisory metadata must never hide a verified result.
        return ()
    return (primary, *(item.product_id for item in extras)) if primary else ()
