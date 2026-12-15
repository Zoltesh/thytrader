"""Private PostgreSQL databases for integration tests that start at Alembic head."""

from __future__ import annotations

import asyncio
from contextlib import contextmanager
import os
from typing import TYPE_CHECKING
from urllib.parse import urlsplit
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import create_async_engine

if TYPE_CHECKING:
    from collections.abc import Iterator


def _admin_url() -> str:
    """Only create disposable databases on a private loopback test server."""
    url = os.environ.get("THYTRADER_TEST_DATABASE_URL", "")
    parsed = urlsplit(url)
    if (
        parsed.hostname not in {"127.0.0.1", "localhost", "::1"}
        or parsed.port == 5439
        or "test" not in parsed.path
    ):
        raise AssertionError("Template databases require a private loopback test server.")
    return url


def _admin(statement: str) -> None:
    """Execute database maintenance outside a transaction."""

    async def run() -> None:
        engine = create_async_engine(_admin_url(), isolation_level="AUTOCOMMIT")
        try:
            async with engine.connect() as connection:
                await connection.execute(text(statement))
        finally:
            await engine.dispose()

    asyncio.run(run())


def _url(name: str) -> str:
    """Point the test server URL at one disposable database."""
    return make_url(_admin_url()).set(database=name).render_as_string(hide_password=False)


@pytest.fixture(scope="session")
def postgres_template() -> Iterator[str]:
    """Migrate once per worker, then prevent connections from changing the template."""
    # Test modules read the worker-specific database URL at import time, after plugin setup.
    from tests.persistence.test_migration_0048_strategy_root import _alembic  # noqa: PLC0415

    name = f"thytrader_tpl_{uuid4().hex[:12]}"
    _admin(f'CREATE DATABASE "{name}"')
    try:
        migrated = _alembic(_url(name), "head")
        assert migrated.returncode == 0, migrated.stderr
        _admin(f'ALTER DATABASE "{name}" WITH ALLOW_CONNECTIONS false')
        yield name
    finally:
        _admin(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')


@contextmanager
def cloned_database(template: str) -> Iterator[str]:
    """Provide a fresh copy, including seed rows and migration metadata."""
    name = f"thytrader_mig_{uuid4().hex[:12]}"
    _admin(f'CREATE DATABASE "{name}" TEMPLATE "{template}"')
    try:
        yield _url(name)
    finally:
        _admin(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')


@pytest.fixture
def migrated_database(postgres_template: str) -> Iterator[str]:
    """Each test may commit, downgrade or upgrade without touching any other test."""
    with cloned_database(postgres_template) as url:
        yield url
