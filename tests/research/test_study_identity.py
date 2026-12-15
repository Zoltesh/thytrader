"""Plan reuse must be as precise as the children it can bypass (ADR 0158)."""

from __future__ import annotations

from datetime import timedelta
from hashlib import sha256
import json
from typing import TYPE_CHECKING

from tests.research.test_studies import _grid_sweep, _holdout, _published, _reference_publication
from thytrader.research import study_identity
from thytrader.research.study_models import ResearchStudyRequest, StudyKind
from thytrader.research.study_planning import plan_study
from thytrader.research.sweep_selection import SelectionMetric

if TYPE_CHECKING:
    import pytest


def _plan(**changes: object) -> str:
    data = _holdout().model_dump()
    request = ResearchStudyRequest.model_validate({**data, **changes})
    return plan_study(
        request, publications={"sha256:" + "a" * 64: _published("BTC-USD")}
    ).plan_fingerprint


def test_plan_fingerprint_ignores_request_bounds_when_windows_match() -> None:
    """An unused extra hour at the tail of a walk-forward does not add a fold."""
    request = _holdout()
    data = request.model_dump(exclude_none=True, exclude={"oos_fraction", "kind"})
    walk = ResearchStudyRequest(
        **data, kind=StudyKind.WALK_FORWARD, in_sample_bars=96, out_of_sample_bars=48, step_bars=48
    )
    longer = walk.model_copy(update={"evaluation_end": walk.evaluation_end + timedelta(hours=1)})
    publications = {"sha256:" + "a" * 64: _published("BTC-USD")}
    first = plan_study(walk, publications=publications)
    second = plan_study(longer, publications=publications)
    assert first.request_fingerprint != second.request_fingerprint
    assert first.windows == second.windows
    assert first.plan_fingerprint == second.plan_fingerprint


def test_plan_binds_every_cost_and_capital_assumption() -> None:
    """Exercise changes to both flat and nested inputs against identical windows."""
    tier = {"minimum_volume": "100", "maker_fee_rate": "0.0005", "taker_fee_rate": "0.001"}
    schedule = {"tiers": [tier]}
    seeded = {**schedule, "history": [{"age_seconds": 10, "notional": "75"}]}
    plans = [
        _plan(),
        _plan(initial_quote_balance="500"),
        _plan(maker_fee_rate="0.0005"),
        _plan(taker_fee_rate="0.003"),
        _plan(fixed_slippage_bps="15"),
        _plan(spread_bps="10"),
        _plan(execution_stress={"entry_latency_bars": 1}),
        _plan(execution_stress={"entry_latency_bars": 2}),
        _plan(volume_fee_schedule=schedule),
        _plan(volume_fee_schedule=seeded),
    ]
    assert len(set(plans)) == len(plans)
    assert _plan(spread_bps="0.0", initial_quote_balance="10000.0") == _plan()
    assert _plan(maker_fee_rate="0.0010") == _plan()


def test_selection_metric_changes_the_plan_without_changing_children() -> None:
    """In-sample selection changes the meaning of a sweep over the very same grid."""
    published = _reference_publication()
    request = _grid_sweep(published, fast=2, slow=2, kind=StudyKind.PARAMETER_SWEEP)
    other = request.model_copy(
        update={"selection_metric": SelectionMetric.MAXIMUM_DRAWDOWN_FRACTION}
    )
    publications = {published.strategy_fingerprint: published}
    first = plan_study(request, publications=publications)
    second = plan_study(other, publications=publications)
    assert first.windows == second.windows
    assert first.plan_fingerprint != second.plan_fingerprint


def test_simulator_changes_and_legacy_catalog_entries_miss(monkeypatch: pytest.MonkeyPatch) -> None:
    """A schedule alone cannot establish that child evidence still applies."""
    request = _holdout()
    first = plan_study(request, publications={"sha256:" + "a" * 64: _published("BTC-USD")})
    legacy = first.model_dump(
        mode="json", exclude_none=True, include={"kind", "timeframe", "windows"}
    )
    raw = json.dumps(legacy, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    assert first.plan_fingerprint != "sha256:" + sha256(raw.encode()).hexdigest()
    monkeypatch.setattr(study_identity, "SIMULATION_SEMANTICS", "future")
    assert first.plan_fingerprint != _plan()
    assert first.request_fingerprint == study_identity.request_fingerprint(request)
