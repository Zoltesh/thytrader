"""A retired paper book releases capital only when the snapshot proves it (ADR 0157)."""

from __future__ import annotations

from dataclasses import replace

import pytest

from tests.operator_diagnostics.test_projection_observability import _order
from tests.operator_diagnostics.test_readiness_preflight import (
    ScriptedExchange,
    _codes,
    _deployment,
)
from tests.strategy_fakes import SeededStrategyStore
from thytrader.operator.readiness import build_readiness_report
from thytrader.portfolio.service import PortfolioService
from thytrader.portfolios.store_memory import InMemoryPortfolioStore
from thytrader.risk.store import InMemoryRiskPolicyStore
from thytrader.trading.memory import InMemoryExecutionStore
from thytrader.trading.models import DeploymentMode, DeploymentStatus, OrderStatus, RuntimePhase


@pytest.mark.anyio
@pytest.mark.parametrize("state", ["flat", "paused", "running", "pending", "unpriced", "unsettled"])
async def test_paper_commitments_require_retained_risk(state: str) -> None:
    """Keep all books visible, including old USD books alongside USDC commitments."""
    store = InMemoryExecutionStore()
    for product in ("BTC-USDC", "BTC-USD"):
        book = _deployment(
            product_id=product,
            mode=DeploymentMode.PAPER,
            paper_cash="100",
            status=DeploymentStatus(state)
            if state in {"paused", "running"}
            else DeploymentStatus.STOPPED,
        )
        if state == "pending":
            book = replace(book, phase=RuntimePhase.PENDING_ENTRY)
        await store.create_deployment(book)
        if state == "unpriced":
            order = await _order(store, book, product=product, filled="0", status=OrderStatus.OPEN)
            await store.save_order(replace(order, price=None))
        if state == "unsettled":
            await _order(store, book, product=product)
    report = await build_readiness_report(
        portfolio=PortfolioService(ScriptedExchange(), demo=False),
        execution=store,
        risk_policies=InMemoryRiskPolicyStore(),
        portfolios=InMemoryPortfolioStore(SeededStrategyStore()),
    )
    assert len(report.payload.deployments) == 2
    paper = report.payload.paper
    assert paper is not None
    assert paper.books == (0 if state == "flat" else 1)
    assert paper.committed_starting_cash == ("0" if state == "flat" else "100")
    assert ("READINESS_SCOPE_INCOMPLETE" in _codes(report)) is (state != "flat")
