"""Canonical SHA-256 identities and JSON of research study requests, plans, and studies."""

from __future__ import annotations

from hashlib import sha256
import json
from typing import TYPE_CHECKING

from pydantic import TypeAdapter

from thytrader.evaluation.models import SIMULATION_SEMANTICS, CostAssumptions, DecimalText

if TYPE_CHECKING:
    from thytrader.research.study_models import (
        ResearchStudy,
        ResearchStudyPlan,
        ResearchStudyRequest,
    )

_FINGERPRINT_PREFIX = "sha256:"
_CAPITAL = TypeAdapter(DecimalText)


def request_fingerprint(request: ResearchStudyRequest) -> str:
    """Return the SHA-256 identity of the canonical study request."""
    payload = request.model_dump(mode="json", exclude_none=True)
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return f"{_FINGERPRINT_PREFIX}{sha256(canonical.encode()).hexdigest()}"


def plan_fingerprint(plan: ResearchStudyPlan, *, request: ResearchStudyRequest) -> str:
    """Hash the effective windows and the assumptions shared by every child (ADR 0158)."""
    # An unused tail of the requested period can change without adding a fold.
    # Bind shared inputs once, even for a large grid with a long fee history.
    costs = CostAssumptions(
        maker_fee_rate=request.maker_fee_rate,
        taker_fee_rate=request.taker_fee_rate,
        fixed_slippage_bps=request.fixed_slippage_bps,
        spread_bps=request.spread_bps if request.spread_bps is not None else "0",
        execution_stress=request.execution_stress,
        volume_fee_schedule=request.volume_fee_schedule,
    )
    windows = [window.model_dump(mode="json", exclude_none=True) for window in plan.windows]
    payload = {
        "simulation_semantics": SIMULATION_SEMANTICS,
        "initial_quote_balance": _CAPITAL.validate_python(request.initial_quote_balance),
        "costs": costs.model_dump(mode="json"),
        "selection_metric": request.selection_metric.value,
        "kind": plan.kind.value,
        "timeframe": plan.timeframe,
        "windows": windows,
    }
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return f"{_FINGERPRINT_PREFIX}{sha256(canonical.encode()).hexdigest()}"


def study_fingerprint(study: ResearchStudy) -> str:
    """Return the SHA-256 identity of the derived study excluding its own fingerprint."""
    payload = study.model_dump(mode="json", exclude_none=True)
    payload.pop("study_fingerprint", None)
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return f"{_FINGERPRINT_PREFIX}{sha256(canonical.encode()).hexdigest()}"


def canonical_study_json(study: ResearchStudy) -> str:
    """Return the stored canonical study document including its fingerprint."""
    payload = study.model_dump(mode="json", exclude_none=True)
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
