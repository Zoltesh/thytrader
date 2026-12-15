"""Futures and mixed-product fee-evidence readiness tests."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from decimal import Decimal
from unittest.mock import AsyncMock, Mock
from uuid import UUID

import pytest

from thytrader.exchanges.fees import FeeProfile
from thytrader.exchanges.read_errors import (
    ExchangeReadError,
    ExchangeReadFailure,
    ExchangeReadFailureKind,
    ExchangeReadOperation,
)
from thytrader.operator.models import ReportStatus
from thytrader.operator.readiness import build_readiness_report
from thytrader.operator.readiness_fees import _fee_evidence
from thytrader.operator.readiness_models import ReadinessFinding, ReadinessSeverity
from thytrader.portfolio.demo import DemoExchangeAccount
from thytrader.portfolio.service import PortfolioService
from thytrader.risk.store import InMemoryRiskPolicyStore
from thytrader.trading.ids import uuid7
from thytrader.trading.memory import InMemoryExecutionStore
from thytrader.trading.models import (
    Deployment,
    DeploymentMode,
    DeploymentSnapshot,
    DeploymentStatus,
    RuntimePhase,
)

_NOW = datetime(2026, 10, 10, 12, 0, tzinfo=UTC)
_SPOT_PRODUCT = "BTC-USD"
_FUTURES_PRODUCT = "BIP-20DEC30-CDE"
_SPOT_PROFILE = FeeProfile(
    maker_fee_rate=Decimal("0.004"),
    taker_fee_rate=Decimal("0.006"),
    fee_tier="fixture spot",
    usd_volume_30d=Decimal(0),
    as_of=_NOW,
)
_FUTURES_PROFILE = FeeProfile(
    maker_fee_rate=Decimal("0.0005"),
    taker_fee_rate=Decimal("0.001"),
    fee_tier="fixture futures",
    usd_volume_30d=Decimal(0),
    as_of=_NOW,
)


def _paper_book(
    product_id: str,
    *,
    maker: str | None,
    taker: str | None,
    status: DeploymentStatus = DeploymentStatus.RUNNING,
) -> DeploymentSnapshot:
    """Build one paper deployment snapshot with explicit or default fee assumptions."""
    deployment = Deployment(
        id=uuid7(_NOW),
        strategy_fingerprint="sha256:" + "a" * 64,
        strategy_id=UUID(int=1),
        product_id=product_id,
        mode=DeploymentMode.PAPER,
        status=status,
        paper_starting_cash=Decimal("1000"),
        paper_maker_fee_rate=None if maker is None else Decimal(maker),
        paper_taker_fee_rate=None if taker is None else Decimal(taker),
        cash=Decimal("1000"),
        phase=RuntimePhase.FLAT,
        created_at=_NOW,
        updated_at=_NOW,
    )
    return DeploymentSnapshot(deployment=deployment, position=None, orders=(), fills=())


def _failure(
    operation: ExchangeReadOperation, kind: ExchangeReadFailureKind = ExchangeReadFailureKind.HTTP
) -> ExchangeReadError:
    """Return a typed exchange read failure for one fee schedule."""
    return ExchangeReadError(
        ExchangeReadFailure(
            operation=operation,
            kind=kind,
            http_status=503 if kind is ExchangeReadFailureKind.HTTP else None,
        )
    )


def _exchange(
    *,
    spot: FeeProfile | Exception | None = _SPOT_PROFILE,
    futures: FeeProfile | Exception | None = _FUTURES_PROFILE,
) -> Mock:
    """Build a mock exchange with configurable spot and futures fee profiles."""
    exchange = Mock()
    if isinstance(spot, Exception):
        exchange.get_fee_profile = AsyncMock(side_effect=spot)
    else:
        exchange.get_fee_profile = AsyncMock(return_value=spot)
    if futures is None:
        del exchange.get_futures_fee_profile
    elif isinstance(futures, Exception):
        exchange.get_futures_fee_profile = AsyncMock(side_effect=futures)
    else:
        exchange.get_futures_fee_profile = AsyncMock(return_value=futures)
    exchange.get_balances = AsyncMock(return_value=())
    return exchange


def test_futures_only_matching_book_uses_futures_schedule_without_optimism_warning() -> None:
    """A paper futures book matching the futures schedule is clean even when spot is costlier."""
    book = _paper_book(_FUTURES_PRODUCT, maker="0.0005", taker="0.001")
    exchange = _exchange(spot=_SPOT_PROFILE, futures=_FUTURES_PROFILE)
    findings: list[ReadinessFinding] = []
    evidence = asyncio.run(
        _fee_evidence(PortfolioService(exchange), {book.deployment.id: book}, findings)
    )
    assert evidence.optimistic_books == ()
    assert evidence.account_fee_tier == "fixture futures"
    assert evidence.account_maker_fee_rate == "0.0005"
    assert evidence.account_taker_fee_rate == "0.001"
    assert evidence.unavailable_reason is None
    assert evidence.read_failure is None
    assert findings == []
    exchange.get_futures_fee_profile.assert_awaited_once()
    exchange.get_fee_profile.assert_not_awaited()


@pytest.mark.parametrize(
    ("maker", "taker", "expected_maker_gap", "expected_taker_gap"),
    [
        ("0.0002", "0.0005", "0.0003", "0.0005"),
        ("0.0005", "0.0004", "0", "0.0006"),
    ],
)
def test_futures_only_optimistic_book_reports_futures_schedule_gap(
    maker: str, taker: str, expected_maker_gap: str, expected_taker_gap: str
) -> None:
    """A futures book cheaper than the futures schedule (maker or taker) is flagged."""
    book = _paper_book(_FUTURES_PRODUCT, maker=maker, taker=taker)
    exchange = _exchange(spot=_SPOT_PROFILE, futures=_FUTURES_PROFILE)
    findings: list[ReadinessFinding] = []
    evidence = asyncio.run(
        _fee_evidence(PortfolioService(exchange), {book.deployment.id: book}, findings)
    )
    assert len(evidence.optimistic_books) == 1
    row = evidence.optimistic_books[0]
    assert row.deployment_id == book.deployment.id
    assert row.account_maker_fee_rate == "0.0005"
    assert row.account_taker_fee_rate == "0.001"
    assert row.maker_gap == expected_maker_gap
    assert row.taker_gap == expected_taker_gap
    assert [f.reason_code for f in findings] == ["PAPER_FEE_ASSUMPTION_MORE_OPTIMISTIC"]


@pytest.mark.parametrize(
    ("futures_result", "expected_kind"),
    [
        (None, ExchangeReadFailureKind.UNSUPPORTED),
        (_failure(ExchangeReadOperation.FUTURES_FEES), ExchangeReadFailureKind.HTTP),
        (RuntimeError("boom"), None),
    ],
)
def test_missing_futures_fee_evidence_discloses_unknown_without_spot_fallback(
    futures_result: Exception | None, expected_kind: ExchangeReadFailureKind | None
) -> None:
    """Unavailable futures fees never fall back to spot and emit FEE_EVIDENCE_UNAVAILABLE."""
    book = _paper_book(_FUTURES_PRODUCT, maker="0.0005", taker="0.001")
    exchange = _exchange(spot=_SPOT_PROFILE, futures=futures_result)
    findings: list[ReadinessFinding] = []
    evidence = asyncio.run(
        _fee_evidence(PortfolioService(exchange), {book.deployment.id: book}, findings)
    )
    assert evidence.optimistic_books == ()
    assert evidence.account_maker_fee_rate is None
    assert evidence.unavailable_reason == "read_failure"
    if expected_kind is None:
        assert evidence.read_failure is None
    else:
        assert evidence.read_failure is not None
        assert evidence.read_failure.operation is ExchangeReadOperation.FUTURES_FEES
        assert evidence.read_failure.kind is expected_kind
    assert [f.reason_code for f in findings] == ["FEE_EVIDENCE_UNAVAILABLE"]
    assert findings[0].severity is ReadinessSeverity.UNKNOWN
    assert "futures" in findings[0].detail.lower()


def test_mixed_spot_and_futures_books_each_compare_against_their_own_schedule() -> None:
    """Spot books use the spot profile and futures books use the futures profile simultaneously."""
    spot_ok = _paper_book(_SPOT_PRODUCT, maker="0.004", taker="0.006")
    spot_cheap = _paper_book("ETH-USD", maker="0.001", taker="0.002")
    fut_ok = _paper_book(_FUTURES_PRODUCT, maker="0.0005", taker="0.001")
    fut_cheap = _paper_book("ETP-20DEC30-CDE", maker="0.0001", taker="0.0005")
    exchange = _exchange(spot=_SPOT_PROFILE, futures=_FUTURES_PROFILE)

    # Matching mixed books produce no warning.
    findings_clean: list[ReadinessFinding] = []
    clean = asyncio.run(
        _fee_evidence(
            PortfolioService(exchange),
            {spot_ok.deployment.id: spot_ok, fut_ok.deployment.id: fut_ok},
            findings_clean,
        )
    )
    assert clean.optimistic_books == ()
    assert clean.unavailable_reason is None
    assert findings_clean == []

    # Both optimistic books report their own schedule's rates and gaps.
    findings_both: list[ReadinessFinding] = []
    both = asyncio.run(
        _fee_evidence(
            PortfolioService(exchange),
            {
                spot_ok.deployment.id: spot_ok,
                spot_cheap.deployment.id: spot_cheap,
                fut_ok.deployment.id: fut_ok,
                fut_cheap.deployment.id: fut_cheap,
            },
            findings_both,
        )
    )
    by_id = {row.deployment_id: row for row in both.optimistic_books}
    assert set(by_id) == {spot_cheap.deployment.id, fut_cheap.deployment.id}
    assert by_id[spot_cheap.deployment.id].account_maker_fee_rate == "0.004"
    assert by_id[spot_cheap.deployment.id].maker_gap == "0.003"
    assert by_id[fut_cheap.deployment.id].account_maker_fee_rate == "0.0005"
    assert by_id[fut_cheap.deployment.id].maker_gap == "0.0004"
    assert [f.reason_code for f in findings_both] == ["PAPER_FEE_ASSUMPTION_MORE_OPTIMISTIC"]


def test_mixed_books_with_missing_futures_evidence_still_judge_spot_and_flag_missing_futures() -> (
    None
):
    """Spot optimism is still detected while missing futures evidence is disclosed explicitly."""
    spot_cheap = _paper_book(_SPOT_PRODUCT, maker="0.001", taker="0.002")
    fut_book = _paper_book(_FUTURES_PRODUCT, maker="0.0005", taker="0.001")
    exchange = _exchange(spot=_SPOT_PROFILE, futures=_failure(ExchangeReadOperation.FUTURES_FEES))
    findings: list[ReadinessFinding] = []
    evidence = asyncio.run(
        _fee_evidence(
            PortfolioService(exchange),
            {spot_cheap.deployment.id: spot_cheap, fut_book.deployment.id: fut_book},
            findings,
        )
    )
    assert [row.deployment_id for row in evidence.optimistic_books] == [spot_cheap.deployment.id]
    assert evidence.account_maker_fee_rate == "0.004"
    assert evidence.unavailable_reason == "read_failure"
    assert evidence.read_failure is not None
    assert evidence.read_failure.operation is ExchangeReadOperation.FUTURES_FEES
    assert {f.reason_code for f in findings} == {
        "FEE_EVIDENCE_UNAVAILABLE",
        "PAPER_FEE_ASSUMPTION_MORE_OPTIMISTIC",
    }
    unavailable = next(f for f in findings if f.reason_code == "FEE_EVIDENCE_UNAVAILABLE")
    assert "futures" in unavailable.detail.lower()


def test_mixed_books_with_missing_spot_evidence_still_judge_futures_and_flag_missing_spot() -> None:
    """Futures optimism is still detected when spot fee evidence fails; spot is not guessed."""
    spot_book = _paper_book(_SPOT_PRODUCT, maker="0.001", taker="0.002")
    fut_cheap = _paper_book(_FUTURES_PRODUCT, maker="0.0001", taker="0.0005")
    exchange = _exchange(spot=_failure(ExchangeReadOperation.FEES), futures=_FUTURES_PROFILE)
    findings: list[ReadinessFinding] = []
    evidence = asyncio.run(
        _fee_evidence(
            PortfolioService(exchange),
            {spot_book.deployment.id: spot_book, fut_cheap.deployment.id: fut_cheap},
            findings,
        )
    )
    assert [row.deployment_id for row in evidence.optimistic_books] == [fut_cheap.deployment.id]
    assert evidence.optimistic_books[0].account_maker_fee_rate == "0.0005"
    assert evidence.account_maker_fee_rate is None
    assert evidence.unavailable_reason == "read_failure"
    assert evidence.read_failure is not None
    assert evidence.read_failure.operation is ExchangeReadOperation.FEES
    assert {f.reason_code for f in findings} == {
        "FEE_EVIDENCE_UNAVAILABLE",
        "PAPER_FEE_ASSUMPTION_MORE_OPTIMISTIC",
    }


def test_mixed_books_with_both_schedules_missing_disclose_both() -> None:
    """When neither schedule can be read, no book is judged and both gaps are named."""
    spot_book = _paper_book(_SPOT_PRODUCT, maker="0.001", taker="0.002")
    fut_book = _paper_book(_FUTURES_PRODUCT, maker="0.0005", taker="0.001")
    exchange = _exchange(
        spot=_failure(ExchangeReadOperation.FEES),
        futures=_failure(ExchangeReadOperation.FUTURES_FEES),
    )
    findings: list[ReadinessFinding] = []
    evidence = asyncio.run(
        _fee_evidence(
            PortfolioService(exchange),
            {spot_book.deployment.id: spot_book, fut_book.deployment.id: fut_book},
            findings,
        )
    )
    assert evidence.optimistic_books == ()
    assert evidence.unavailable_reason == "read_failure"
    assert [f.reason_code for f in findings] == ["FEE_EVIDENCE_UNAVAILABLE"]
    assert "spot and futures" in findings[0].detail.lower()


def test_demo_mode_with_futures_paper_book_does_not_flag_read_failure() -> None:
    """Demo adapters lack futures fee endpoints and must stay labeled demo without errors."""
    fut_book = _paper_book(_FUTURES_PRODUCT, maker="0.0005", taker="0.001")
    findings: list[ReadinessFinding] = []
    evidence = asyncio.run(
        _fee_evidence(
            PortfolioService(DemoExchangeAccount(), demo=True),
            {fut_book.deployment.id: fut_book},
            findings,
        )
    )
    assert evidence.demo is True
    assert evidence.unavailable_reason is None
    assert evidence.optimistic_books == ()
    assert findings == []


def test_stopped_futures_paper_book_does_not_trigger_futures_fee_read() -> None:
    """Stopped futures books never fill again and do not require futures fee evidence."""
    spot_ok = _paper_book(_SPOT_PRODUCT, maker="0.004", taker="0.006")
    stopped_fut = _paper_book(
        _FUTURES_PRODUCT, maker="0.0001", taker="0.0001", status=DeploymentStatus.STOPPED
    )
    exchange = _exchange(spot=_SPOT_PROFILE, futures=None)
    findings: list[ReadinessFinding] = []
    evidence = asyncio.run(
        _fee_evidence(
            PortfolioService(exchange),
            {spot_ok.deployment.id: spot_ok, stopped_fut.deployment.id: stopped_fut},
            findings,
        )
    )
    assert evidence.unavailable_reason is None
    assert evidence.optimistic_books == ()
    assert findings == []


def test_readiness_report_degrades_fees_component_when_futures_fees_unavailable() -> None:
    """End-to-end readiness report marks the fees component degraded for missing futures fees."""

    class _ExchangeWithoutFuturesFees(DemoExchangeAccount):
        """Expose only spot rates to the readiness service."""

        async def get_fee_profile(self) -> FeeProfile:
            """Return the distinct spot schedule."""
            return _SPOT_PROFILE

    async def scenario() -> None:
        """Verify the missing futures schedule propagates into the report."""
        store = InMemoryExecutionStore()
        book = _paper_book(_FUTURES_PRODUCT, maker="0.0005", taker="0.001")
        await store.create_deployment(book.deployment)
        report = await build_readiness_report(
            portfolio=PortfolioService(_ExchangeWithoutFuturesFees(), demo=False),
            execution=store,
            risk_policies=InMemoryRiskPolicyStore(),
            portfolios=None,
        )
        assert report.payload.fee_evidence.optimistic_books == ()
        assert report.payload.fee_evidence.unavailable_reason == "read_failure"
        fee_components = [c for c in report.components if c.name == "fees"]
        assert len(fee_components) == 1
        assert fee_components[0].status is ReportStatus.DEGRADED
        assert fee_components[0].reason_code == "FEE_EVIDENCE_UNAVAILABLE"

    asyncio.run(scenario())
