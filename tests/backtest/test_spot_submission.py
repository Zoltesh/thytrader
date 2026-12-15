"""Reject incomplete spot catalogs before accepting work or publishing a run."""

from unittest.mock import AsyncMock

from fastapi.testclient import TestClient
import pytest

from tests.api.test_backtests import _ImmediateSubmitter
from tests.backtest.test_spot_product_rules import _rules
from tests.backtest.test_submission import _LoadedStrategyStore, _request, _UnusedDatasetStore
from tests.research.test_study_identity import _plan
from thytrader.api.app import create_app
from thytrader.backtest.kernel import BacktestSimulationError
from thytrader.backtest.submission import BacktestSubmissionRejectedError, StoreBacktestSubmitter
from thytrader.config import Settings
from thytrader.evaluation.stress import ExecutionStress
from thytrader.research.jobs import ResearchExecutionMode
from thytrader.research.study_planning import StudyPlanningError
from thytrader.strategies.authoring import create_template_strategy
from thytrader.strategies.memory_store import InMemoryStrategyStore


def test_incomplete_catalog_cannot_queue_an_async_job() -> None:
    """Even an explicitly bound dataset needs the right market's rules."""
    strategies = InMemoryStrategyStore()
    snapshot = strategies.seed_definition(create_template_strategy())
    app = create_app(
        Settings(_env_file=None),
        backtest_submitter=_ImmediateSubmitter(),
        strategy_store=strategies,
        research_execution=ResearchExecutionMode.IN_PROCESS,
    )
    request = _request().model_dump(mode="json", exclude={"strategy_fingerprint"})
    request["strategy_id"] = str(snapshot.definition.strategy_id)
    request["execution_stress"] = {"spot_product_rules": [_rules("ETH-USD").model_dump()]}
    with TestClient(app) as client:
        response = client.post("/api/v1/backtests?async=true", json=request)
    assert response.status_code == 422
    assert "spot_product_rules" in response.json()["detail"]["message"]


def test_study_planning_rejects_missing_coverage_and_hashes_pinned_rules() -> None:
    """A caller can check coverage and distinguish plans before producing children."""
    with pytest.raises(StudyPlanningError, match="BTC-USD"):
        _plan(execution_stress={"spot_product_rules": [_rules("ETH-USD")]})
    assert _plan(execution_stress={"spot_product_rules": [_rules()]}) != _plan()


@pytest.mark.anyio
async def test_missing_product_cannot_publish_a_run(monkeypatch: pytest.MonkeyPatch) -> None:
    """A worker must also validate direct requests before publishing anything."""
    submitter = object.__new__(StoreBacktestSubmitter)
    runs = AsyncMock()
    monkeypatch.setattr(submitter, "_strategy_store", _LoadedStrategyStore(), raising=False)
    monkeypatch.setattr(submitter, "_run_store", runs, raising=False)
    monkeypatch.setattr(submitter, "_dataset_store", _UnusedDatasetStore(), raising=False)
    stress = ExecutionStress(spot_product_rules=(_rules("ETH-USD"),))
    with pytest.raises(BacktestSubmissionRejectedError, match="BTC-USD"):
        await submitter.submit(_request().model_copy(update={"execution_stress": stress}))
    runs.load_by_execution_fingerprint.assert_not_awaited()
    runs.publish.assert_not_awaited()


@pytest.mark.anyio
async def test_impossible_simulated_exit_is_a_rejection(monkeypatch: pytest.MonkeyPatch) -> None:
    """A declared fill assumption left unsellable inventory. The service is available."""
    submitter = object.__new__(StoreBacktestSubmitter)
    monkeypatch.setattr(submitter, "_strategy_store", _LoadedStrategyStore(), raising=False)
    monkeypatch.setattr(submitter, "_run_store", AsyncMock(), raising=False)
    monkeypatch.setattr(submitter, "_dataset_store", _UnusedDatasetStore(), raising=False)
    monkeypatch.setattr(submitter, "_result_store", AsyncMock(), raising=False)
    simulate = AsyncMock(side_effect=BacktestSimulationError("exit below pinned minimum"))
    monkeypatch.setattr("thytrader.backtest.submission.evaluate_and_publish_backtest", simulate)
    with pytest.raises(BacktestSubmissionRejectedError, match="exit below pinned"):
        await submitter.submit(_request())
