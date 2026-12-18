"""A recorded supervision pause cannot undo a manual paper resume between bars."""

from __future__ import annotations

from dataclasses import replace

import pytest

from tests.execution.decision_support import Catalog, paper_book, strategy
from tests.execution_worker.test_alert_pause_races import _service
from tests.execution_worker.test_safety_supervision import _NOW, _cycle, _deployment
from thytrader.alerts.models import AlertCode
from thytrader.alerts.store import InMemoryAlertStore
from thytrader.execution.service import set_deployment_status
from thytrader.execution_worker import service as worker
from thytrader.strategies.models import StrategyDefinition
from thytrader.trading.memory import InMemoryExecutionStore
from thytrader.trading.models import DeploymentMode, DeploymentStatus, LifecycleCommand

pytestmark = pytest.mark.anyio


@pytest.mark.parametrize("next_error", [False, True])
async def test_paper_resume_survives_idle_cycles_until_new_evidence(
    monkeypatch: pytest.MonkeyPatch, *, next_error: bool
) -> None:
    """Restart and warmup preserve the incident without recycling the same pause."""
    payload = strategy().model_dump(mode="python", by_alias=True)
    payload["timeframe"] = "6h"
    definition = StrategyDefinition.model_validate(payload)
    execution, snapshot = await paper_book(definition)
    book = snapshot.deployment
    alerts = InMemoryAlertStore()

    async def fail(**_kwargs: object) -> None:
        """Model a failed venue read."""
        raise OSError("unavailable")

    async def idle(**_kwargs: object) -> None:
        """No new decision is due."""

    async def advance(**_kwargs: object) -> None:
        """Simulate the next completed decision."""
        current = execution.deployments[book.id]
        await execution.save_deployment(replace(current, last_evaluated_bar=_NOW))

    monkeypatch.setattr(worker, "_process_one", fail)
    for _ in range(4):
        await _cycle(execution, _service(alerts))
    monkeypatch.setattr(worker, "_process_one", idle)
    await _cycle(execution, _service(alerts))
    assert execution.deployments[book.id].status is DeploymentStatus.PAUSED
    await set_deployment_status(
        store=execution,
        deployment_id=book.id,
        status=DeploymentStatus.RUNNING,
        publication_store=Catalog(definition),
    )
    for _ in range(2):
        await _cycle(execution, _service(alerts))
        current = execution.deployments[book.id]
        assert current.status is DeploymentStatus.RUNNING
        assert current.mismatch_detail is None
        assert current.lifecycle_command is LifecycleCommand.NONE
        incident = next(
            r for r in await alerts.list_open_alerts() if r.code is AlertCode.WORKER_BOOK_FAILURES
        )
        assert incident.occurrences == 4
    monkeypatch.setattr(worker, "_process_one", fail if next_error else advance)
    await _cycle(execution, _service(alerts))
    failures = [
        r for r in await alerts.list_open_alerts() if r.code is AlertCode.WORKER_BOOK_FAILURES
    ]
    if next_error:
        assert execution.deployments[book.id].status is DeploymentStatus.PAUSED
        assert failures[0].occurrences == 5
    else:
        assert execution.deployments[book.id].status is DeploymentStatus.RUNNING
        assert not failures


async def test_live_threshold_still_retried(monkeypatch: pytest.MonkeyPatch) -> None:
    """The paper exception cannot exempt a live book from its existing controls."""
    execution = InMemoryExecutionStore()
    book = await execution.create_deployment(replace(_deployment(), mode=DeploymentMode.LIVE))
    alerts = InMemoryAlertStore()

    async def fail(**_kwargs: object) -> None:
        """Produce repeated errors."""
        raise OSError("unavailable")

    async def idle(**_kwargs: object) -> None:
        """No verified recovery."""

    monkeypatch.setattr(worker, "_process_one", fail)
    for _ in range(3):
        await _cycle(execution, _service(alerts))
    monkeypatch.setattr(worker, "_process_one", idle)
    await _cycle(execution, _service(alerts))
    assert execution.deployments[book.id].status is DeploymentStatus.PAUSED
    await execution.save_deployment(
        replace(
            execution.deployments[book.id],
            status=DeploymentStatus.RUNNING,
            lifecycle_command=LifecycleCommand.NONE,
            mismatch_detail=None,
        )
    )
    await _cycle(execution, _service(alerts))
    assert execution.deployments[book.id].status is DeploymentStatus.PAUSED
