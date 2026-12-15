"""Bounded accounting evidence for deployment list and summary reads (ADR 0157)."""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING, Protocol, runtime_checkable

from thytrader.trading.models import (
    DeploymentSnapshot,
    DeploymentSummarySnapshot,
    summary_as_snapshot,
)
from thytrader.trading.protection import deployment_position_state, working_order_count
from thytrader.trading.protection_models import PositionState

if TYPE_CHECKING:
    from uuid import UUID

    from thytrader.trading.store import ExecutionStore


MAX_SUMMARY_ROWS = 1000
type DeploymentOverview = DeploymentSnapshot | DeploymentSummarySnapshot


@runtime_checkable
class DeploymentOverviewReader(Protocol):
    """Return one coherent observation, without replaying an unbounded history."""

    async def get_deployment_overview(self, deployment_id: UUID) -> DeploymentOverview:
        """Read a complete small book or a conservative inventory summary."""
        ...


async def read_overview(store: ExecutionStore, deployment_id: UUID) -> DeploymentOverview:
    """Older or scoped stores may only provide the conservative inventory projection."""
    if isinstance(store, DeploymentOverviewReader):
        return await store.get_deployment_overview(deployment_id)
    return await store.get_deployment_summary(deployment_id)


def overview_snapshot(view: DeploymentOverview) -> DeploymentSnapshot:
    """Keep a watch-set order on an apparently flat book unresolved, as in ADR 0153."""
    if isinstance(view, DeploymentSummarySnapshot):
        return summary_as_snapshot(view)
    if working_order_count(view.orders) and deployment_position_state(view) is PositionState.FLAT:
        return replace(view, accounting_complete=False)
    return view
