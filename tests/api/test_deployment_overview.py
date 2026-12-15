"""List and detail summaries must never infer zero trades from omitted rows (ADR 0157)."""

from __future__ import annotations

import asyncio
from dataclasses import replace
from decimal import Decimal
from typing import TYPE_CHECKING

from tests.api.test_deployments import _client
from tests.operator_diagnostics.test_projection_observability import _NOW, _fill, _order
from tests.persistence.test_postgres_fill_transaction import _pending_entry_book
from tests.strategy_fakes import SeededStrategyStore
from thytrader.trading import memory
from thytrader.trading.memory import InMemoryExecutionStore
from thytrader.trading.models import IntentPurpose, OrderSide, OrderStatus, RuntimePhase

if TYPE_CHECKING:
    import pytest


def test_empty_then_closed_paper_book_matches_full_detail(monkeypatch: pytest.MonkeyPatch) -> None:
    """The same revision reports one round trip even though summary history stays empty."""
    store = InMemoryExecutionStore()
    book = asyncio.run(
        store.create_deployment(replace(_pending_entry_book(), phase=RuntimePhase.FLAT))
    )
    path = f"/api/v1/deployments/{book.id}"
    with _client(SeededStrategyStore(), store) as client:
        empty = client.get(path).json()
        assert empty["position_state"] == "flat"
        assert empty["ledger"]["trade_count"] == 0
        assert empty["ledger"]["mark_complete"]
        for side, price, purpose, hour in (
            (OrderSide.BUY, "100", IntentPurpose.ENTRY, 10),
            (OrderSide.SELL, "110", IntentPurpose.SIGNAL_EXIT, 11),
        ):
            order = asyncio.run(
                _order(
                    store,
                    book,
                    product=book.product_id,
                    side=side,
                    price=price,
                    purpose=purpose,
                    created_at=_NOW.replace(hour=hour),
                )
            )
            asyncio.run(store.save_fill(replace(_fill(order, applied=True), fee=Decimal("1"))))
        asyncio.run(store.save_deployment(replace(book, cash=Decimal("1008"))))
        full = client.get(path + "?detail=full").json()
        assert full["ledger"]["trade_count"] == 1 and full["ledger"]["mark_complete"]
        assert Decimal(full["ledger"]["total_net_pnl"]) == Decimal("8")
        monkeypatch.setattr(memory, "MAX_SUMMARY_ROWS", 2)
        for row in (
            client.get(path).json(),
            client.get("/api/v1/deployments").json()["deployments"][0],
        ):
            assert row["ledger"] == full["ledger"]
            assert row["revision"] == full["revision"]
            assert row["position_state"] == "flat"
            assert row["book_totals"] == full["book_totals"]
            assert row["book_totals"]["fill_count"] == 2
            assert row["orders"] == row["fills"] == []
            assert row["ledger_omission"] and not row["historical_fills_included"]
        monkeypatch.setattr(memory, "MAX_SUMMARY_ROWS", 1)
        bounded = client.get(path).json()
        assert bounded["ledger"] is None
        assert bounded["position_state"] == "open_unverified"
        assert bounded["book_totals"] == full["book_totals"]
        assert client.get(path + "?detail=full").json()["ledger"] == full["ledger"]


def test_summary_does_not_verify_flat_with_orphan_working_order() -> None:
    """A flat phase cannot retire an unresolved venue order."""
    store = InMemoryExecutionStore()
    book = asyncio.run(
        store.create_deployment(replace(_pending_entry_book(), phase=RuntimePhase.FLAT))
    )
    asyncio.run(_order(store, book, product=book.product_id, status=OrderStatus.OPEN, filled="0"))
    with _client(SeededStrategyStore(), store) as client:
        row = client.get(f"/api/v1/deployments/{book.id}").json()
    assert row["book_totals"]["working_orders"] == 1
    assert row["position_state"] == "open_unverified"
    assert row["ledger"] is None
