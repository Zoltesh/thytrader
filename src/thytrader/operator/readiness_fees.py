"""Fee-evidence and paper-capital sections of the readiness report."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import TYPE_CHECKING

from thytrader.decimal_text import canonical_decimal
from thytrader.exchanges.read_errors import ExchangeReadError, ExchangeReadFailure
from thytrader.market_data.instrument_ids import is_futures_product_id
from thytrader.operator.readiness_account import _ZERO, _inventory_unresolved, _product_quote
from thytrader.operator.readiness_models import (
    ReadinessFeeEvidence,
    ReadinessFeeGapRow,
    ReadinessFinding,
    ReadinessPaperSection,
    ReadinessSeverity,
)
from thytrader.trading.ledger import effective_paper_fee_rates
from thytrader.trading.lifecycle import occupies_risk, occupies_running_slot
from thytrader.trading.models import Deployment, DeploymentMode, DeploymentSnapshot
from thytrader.trading.protection import working_order_count

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable, Mapping, Sequence
    from uuid import UUID

    from thytrader.exchanges.fees import FeeProfile
    from thytrader.portfolio.service import PortfolioService
    from thytrader.risk.models import ActiveRiskPolicy


@dataclass(frozen=True, slots=True)
class _AccountFeeSchedules:
    """Loaded spot and/or futures fee schedules for the scoped paper books."""

    spot_profile: FeeProfile | None
    spot_failure: ExchangeReadFailure | None
    futures_profile: FeeProfile | None
    futures_failure: ExchangeReadFailure | None
    need_spot: bool
    need_futures: bool

    def for_product(self, product_id: str) -> FeeProfile | None:
        """Select the schedule matching one product without cross-product fallback."""
        return self.futures_profile if is_futures_product_id(product_id) else self.spot_profile

    @property
    def summary_profile(self) -> FeeProfile | None:
        """Return the representative schedule for top-level evidence fields."""
        return self.spot_profile if self.need_spot else self.futures_profile

    @property
    def read_failed(self) -> bool:
        """Return whether any required fee schedule could not be read."""
        return (self.need_spot and self.spot_profile is None) or (
            self.need_futures and self.futures_profile is None
        )

    @property
    def failure(self) -> ExchangeReadFailure | None:
        """Return the first typed failure among required fee schedules."""
        if self.need_spot and self.spot_profile is None:
            return self.spot_failure
        if self.need_futures and self.futures_profile is None:
            return self.futures_failure
        return None


async def _read_fee_profile(
    reader: Callable[[], Awaitable[FeeProfile]],
) -> tuple[FeeProfile | None, ExchangeReadFailure | None]:
    """Read one account fee schedule, or return a failure without inventing rates."""
    try:
        return await reader(), None
    except ExchangeReadError as error:
        return None, error.failure
    except Exception:  # noqa: BLE001 - provider failures are redacted at this boundary.
        return None, None


async def _account_fee_profile(
    portfolio: PortfolioService,
) -> tuple[FeeProfile | None, ExchangeReadFailure | None]:
    """Read spot account fee evidence, or return a failure without inventing rates."""
    return await _read_fee_profile(portfolio.get_fee_profile)


async def _account_futures_fee_profile(
    portfolio: PortfolioService,
) -> tuple[FeeProfile | None, ExchangeReadFailure | None]:
    """Read futures account fee evidence, or return a failure without inventing rates."""
    return await _read_fee_profile(portfolio.get_futures_fee_profile)


async def _load_fee_schedules(
    portfolio: PortfolioService,
    *,
    has_spot_paper: bool,
    has_futures_paper: bool,
) -> _AccountFeeSchedules:
    """Fetch only the fee schedules needed for the active paper books."""
    need_spot = portfolio.demo or not has_futures_paper or has_spot_paper
    need_futures = not portfolio.demo and has_futures_paper
    spot_profile: FeeProfile | None = None
    spot_failure: ExchangeReadFailure | None = None
    if need_spot:
        spot_profile, spot_failure = await _account_fee_profile(portfolio)
    futures_profile: FeeProfile | None = None
    futures_failure: ExchangeReadFailure | None = None
    if need_futures:
        futures_profile, futures_failure = await _account_futures_fee_profile(portfolio)
    return _AccountFeeSchedules(
        spot_profile=spot_profile,
        spot_failure=spot_failure,
        futures_profile=futures_profile,
        futures_failure=futures_failure,
        need_spot=need_spot,
        need_futures=need_futures,
    )


def _paper_fee_gap(
    deployment: Deployment, profile: FeeProfile | None, *, demo: bool
) -> ReadinessFeeGapRow | None:
    """Compare one paper book's assumptions with account evidence, if any."""
    if deployment.mode is not DeploymentMode.PAPER:
        return None
    maker, taker = effective_paper_fee_rates(
        deployment.paper_maker_fee_rate, deployment.paper_taker_fee_rate
    )
    maker_gap = taker_gap = None
    optimistic = False
    if profile is not None and not demo:
        maker_gap = profile.maker_fee_rate - maker
        taker_gap = profile.taker_fee_rate - taker
        optimistic = maker_gap > 0 or taker_gap > 0
    return ReadinessFeeGapRow(
        deployment_id=deployment.id,
        product_id=deployment.product_id,
        assumed_maker_fee_rate=canonical_decimal(maker),
        assumed_taker_fee_rate=canonical_decimal(taker),
        account_maker_fee_rate=(
            None if profile is None else canonical_decimal(profile.maker_fee_rate)
        ),
        account_taker_fee_rate=(
            None if profile is None else canonical_decimal(profile.taker_fee_rate)
        ),
        maker_gap=None if maker_gap is None else canonical_decimal(maker_gap),
        taker_gap=None if taker_gap is None else canonical_decimal(taker_gap),
        more_optimistic=optimistic,
    )


def _unavailable_fee_detail(*, spot_missing: bool, futures_missing: bool) -> str:
    """Name which account fee schedule(s) could not be read."""
    if spot_missing and futures_missing:
        return (
            "Account spot and futures fee evidence is unavailable, so paper fee assumptions "
            "were listed but not judged; no comparison was invented."
        )
    if futures_missing:
        return (
            "Account futures fee evidence is unavailable, so paper futures fee assumptions "
            "were listed but not judged; no comparison was invented."
        )
    return (
        "Account fee evidence is unavailable, so paper fee assumptions were "
        "listed but not judged; no comparison was invented."
    )


def _record_fee_findings(
    findings: list[ReadinessFinding],
    *,
    spot_missing: bool,
    futures_missing: bool,
    optimistic: Sequence[ReadinessFeeGapRow],
) -> None:
    """Disclose missing fee evidence or paper assumptions cheaper than the account."""
    if spot_missing or futures_missing:
        findings.append(
            ReadinessFinding(
                reason_code="FEE_EVIDENCE_UNAVAILABLE",
                severity=ReadinessSeverity.UNKNOWN,
                detail=_unavailable_fee_detail(
                    spot_missing=spot_missing, futures_missing=futures_missing
                ),
            )
        )
    if not optimistic:
        return
    worst = max(
        optimistic,
        key=lambda item: max(Decimal(item.maker_gap or "0"), Decimal(item.taker_gap or "0")),
    )
    findings.append(
        ReadinessFinding(
            reason_code="PAPER_FEE_ASSUMPTION_MORE_OPTIMISTIC",
            severity=ReadinessSeverity.ADVISORY,
            deployment_id=worst.deployment_id,
            detail=(
                f"{len(optimistic)} paper book(s) assume cheaper fees than the account "
                f"reports (e.g. maker {worst.assumed_maker_fee_rate} vs "
                f"{worst.account_maker_fee_rate}, taker {worst.assumed_taker_fee_rate} vs "
                f"{worst.account_taker_fee_rate}). Paper and backtest results read more "
                "optimistic than live fills; this disclosure changes no policy."
            ),
        )
    )


async def _fee_evidence(
    portfolio: PortfolioService,
    snapshots: Mapping[UUID, DeploymentSnapshot],
    findings: list[ReadinessFinding],
) -> ReadinessFeeEvidence:
    """Compare running and paused paper fee assumptions with each product's reported schedule.

    Spot paper books compare against the spot fee schedule and futures paper books against
    the futures fee schedule. Missing evidence for either schedule is disclosed explicitly
    without falling back to the other. A stopped book never fills again, so its stored
    rates cannot distort paper results.
    """
    active = tuple(
        snapshot for snapshot in snapshots.values() if occupies_running_slot(snapshot.deployment)
    )
    paper_active = tuple(
        snapshot.deployment
        for snapshot in active
        if snapshot.deployment.mode is DeploymentMode.PAPER
    )
    has_futures_paper = any(is_futures_product_id(item.product_id) for item in paper_active)
    has_spot_paper = any(not is_futures_product_id(item.product_id) for item in paper_active)
    schedules = await _load_fee_schedules(
        portfolio, has_spot_paper=has_spot_paper, has_futures_paper=has_futures_paper
    )
    gaps = tuple(
        row
        for deployment in paper_active
        if (
            row := _paper_fee_gap(
                deployment,
                schedules.for_product(deployment.product_id),
                demo=portfolio.demo,
            )
        )
        is not None
    )
    optimistic = tuple(row for row in gaps if row.more_optimistic)
    defaulting = sum(
        1
        for deployment in paper_active
        if deployment.paper_maker_fee_rate is None or deployment.paper_taker_fee_rate is None
    )
    _record_fee_findings(
        findings,
        spot_missing=schedules.need_spot and has_spot_paper and schedules.spot_profile is None,
        futures_missing=(
            schedules.need_futures and has_futures_paper and schedules.futures_profile is None
        ),
        optimistic=optimistic,
    )
    summary = schedules.summary_profile
    return ReadinessFeeEvidence(
        account_maker_fee_rate=(
            None if summary is None else canonical_decimal(summary.maker_fee_rate)
        ),
        account_taker_fee_rate=(
            None if summary is None else canonical_decimal(summary.taker_fee_rate)
        ),
        account_fee_tier=None if summary is None else summary.fee_tier,
        account_as_of=None if summary is None else summary.as_of,
        demo=portfolio.demo,
        unavailable_reason="read_failure" if schedules.read_failed else None,
        read_failure=schedules.failure,
        paper_books_compared=len(gaps),
        paper_books_defaulting_rates=defaulting,
        optimistic_books=optimistic,
    )


def _paper_section(
    policy: ActiveRiskPolicy | None,
    deployments: Sequence[Deployment],
    snapshots: Mapping[UUID, DeploymentSnapshot],
    warnings: list[str],
) -> ReadinessPaperSection | None:
    """Paper-book committed starting cash versus the policy's paper capital."""
    if policy is None:
        return None
    paper: list[Deployment] = []
    for item in deployments:
        if item.mode is not DeploymentMode.PAPER:
            continue
        snapshot = snapshots.get(item.id)
        # A missing or unresolved read cannot prove that starting cash was released.
        if snapshot is None:
            paper.append(item)
        elif (
            occupies_risk(snapshot)
            or working_order_count(snapshot.orders)
            or _inventory_unresolved(snapshot)
        ):
            paper.append(snapshot.deployment)
    matching = [
        item
        for item in paper
        if _product_quote(item.product_id) == policy.definition.quote_currency
    ]
    if len(matching) != len(paper):
        warnings.append(
            "Paper starting-cash totals exclude other/unknown quote books; no FX assumed."
        )
    committed = sum((item.paper_starting_cash or _ZERO for item in matching), _ZERO)
    return ReadinessPaperSection(
        quote_currency=policy.definition.quote_currency,
        paper_capital_quote=policy.definition.paper_capital_quote,
        committed_starting_cash=canonical_decimal(committed),
        books=len(matching),
    )
