"""Bound list/show accounting work within a single PostgreSQL observation."""

from __future__ import annotations

from typing import TYPE_CHECKING

from sqlalchemy import or_, select
from sqlalchemy.exc import SQLAlchemyError

from thytrader.persistence.postgres_execution_rows import _deployment_from_row
from thytrader.persistence.postgres_execution_snapshots import _snapshot, _summary_snapshot
from thytrader.persistence.postgres_execution_statements import _deployment_select
from thytrader.persistence.schema import (
    execution_fills,
    execution_orders,
    futures_funding_entries,
    order_intents,
)
from thytrader.trading.models import ExecutionStoreError
from thytrader.trading.overview import MAX_SUMMARY_ROWS

if TYPE_CHECKING:
    from uuid import UUID

    from sqlalchemy.ext.asyncio import AsyncEngine

    from thytrader.trading.overview import DeploymentOverview


async def load_overview(engine: AsyncEngine, deployment_id: UUID) -> DeploymentOverview:
    """Probe for a row beyond the cap in each history before loading any of them.

    Read the probe and all evidence under the same snapshot. Orders without fills,
    abandoned intents and hourly funding can grow independently of the fill count.
    """
    oversized = or_(
        *(
            select(1)
            .select_from(table)
            .where(table.c.deployment_id == deployment_id)
            .offset(MAX_SUMMARY_ROWS)
            .exists()
            for table in (execution_fills, execution_orders, order_intents, futures_funding_entries)
        )
    )
    statement = _deployment_select(deployment_id).add_columns(oversized.label("oversized"))
    try:
        async with engine.connect() as connection:
            await connection.execution_options(isolation_level="REPEATABLE READ")
            async with connection.begin():
                row = (await connection.execute(statement)).mappings().one_or_none()
                if row is None:
                    raise ExecutionStoreError("Deployment was not found.")
                deployment = _deployment_from_row(row)
                if row["oversized"]:
                    return await _summary_snapshot(connection, deployment)
                return await _snapshot(connection, deployment)
    except SQLAlchemyError as error:
        raise ExecutionStoreError("Execution storage is unavailable.") from error
