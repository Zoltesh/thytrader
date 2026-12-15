"""A single repeatable read and independent limits for HTTP accounting (ADR 0157)."""

from __future__ import annotations

from dataclasses import replace
from decimal import Decimal
import os
from uuid import uuid4

from pydantic import SecretStr
import pytest
from sqlalchemy import event

from tests.operator_diagnostics.test_projection_observability import _NOW, _fill, _order
from tests.persistence.test_postgres_fill_transaction import _pending_entry_book
from thytrader.api.routes.deployment_serializers import summary_response
from thytrader.persistence import postgres_deployment_overview
from thytrader.persistence.database import create_engine, dispose
from thytrader.persistence.postgres_execution import PostgresExecutionStore
from thytrader.trading.memory import InMemoryExecutionStore
from thytrader.trading.models import (
    DeploymentSnapshot,
    DeploymentSummarySnapshot,
    IntentPurpose,
    OrderSide,
    RuntimePhase,
)


@pytest.mark.anyio
@pytest.mark.skipif(not os.environ.get("THYTRADER_TEST_DATABASE_URL"), reason="Needs PostgreSQL")
async def test_replay_limit_includes_unfilled_intents(monkeypatch: pytest.MonkeyPatch) -> None:
    """One more intent exceeds the budget even when the two fills fit exactly."""
    engine = create_engine(SecretStr(os.environ["THYTRADER_TEST_DATABASE_URL"]))
    store = PostgresExecutionStore(engine)
    fixture = InMemoryExecutionStore()
    try:
        book = await store.create_deployment(
            replace(_pending_entry_book(), phase=RuntimePhase.FLAT, cash=Decimal("1010"))
        )
        await fixture.create_deployment(book)
        for side, price, purpose, hour in (
            (OrderSide.BUY, "100", IntentPurpose.ENTRY, 10),
            (OrderSide.SELL, "110", IntentPurpose.SIGNAL_EXIT, 11),
        ):
            order = await _order(
                fixture,
                book,
                product=book.product_id,
                side=side,
                price=price,
                purpose=purpose,
                created_at=_NOW.replace(hour=hour),
            )
            intent = next(i for i in fixture.intents.values() if i.id == order.intent_id)
            await store.save_intent(intent)
            await store.save_order(order)
            await store.save_fill(_fill(order, applied=True))
        monkeypatch.setattr(postgres_deployment_overview, "MAX_SUMMARY_ROWS", 2)
        isolation: list[str] = []
        event.listen(
            engine.sync_engine, "begin", lambda conn: isolation.append(conn.get_isolation_level())
        )
        view = await store.get_deployment_overview(book.id)
        assert isolation == ["REPEATABLE READ"]
        assert isinstance(view, DeploymentSnapshot)
        response = await summary_response(view)
        assert response.position_state == "flat"
        assert (
            response.ledger and response.ledger.trade_count == 1 and response.ledger.mark_complete
        )
        assert not response.fills and not response.orders
        await store.save_intent(
            replace(next(iter(fixture.intents.values())), id=uuid4(), client_order_id=str(uuid4()))
        )
        clipped = await store.get_deployment_overview(book.id)
        assert isinstance(clipped, DeploymentSummarySnapshot)
        assert clipped.book_totals.fill_count == 2
        assert (await summary_response(clipped)).ledger is None
    finally:
        await dispose(engine)
