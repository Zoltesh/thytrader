"""Opt-in CI collection and isolated databases for pytest-xdist (ADR 0155)."""

from __future__ import annotations

import os
from pathlib import Path
import re
from urllib.parse import urlsplit

import pytest

SUITES = (
    "api",
    "database",
    "operations",
    "migrations",
    "research-worker",
    "markets",
    "execution",
    "core",
)
_TESTS = Path(__file__).resolve().parent


def suite_for(path: Path) -> str:
    """Choose exactly one job for a path relative to tests, including new packages."""
    package = path.parts[0]
    if package == "api":
        # Many API tests build the full app, which makes this suite expensive.
        # Run the research and strategy routes with their underlying packages.
        if path.name.startswith(("test_research", "test_portfolio")):
            return "core"
        if path.name.startswith(("test_backtest", "test_strateg")):
            return "execution"
        return "api"
    if package == "persistence" and path.name.startswith("test_migration_"):
        return "migrations"
    if package == "persistence" and path.name.startswith("test_postgres_"):
        return "database"
    if package in {"alerts", "persistence", "fleet_control", "operator_diagnostics"}:
        return "operations"
    if package == "research_worker":
        return "research-worker"
    if package in {"market_data", "market_data_worker", "exchanges"}:
        return "markets"
    if package in {"execution", "execution_worker", "trading", "risk", "backtest", "strategies"}:
        return "execution"
    return "core"


def pytest_addoption(parser: pytest.Parser) -> None:
    """Register the explicit suite selector only when loaded with -p tests.ci."""
    parser.addoption("--ci-suite", choices=SUITES, required=True, help="CI partition to run")


def pytest_ignore_collect(collection_path: Path, config: pytest.Config) -> bool | None:
    """Avoid importing other suites on every worker. Keep normal directory discovery."""
    if (
        collection_path.is_file()
        and collection_path.is_relative_to(_TESTS)
        and suite_for(collection_path.relative_to(_TESTS)) != config.getoption("ci_suite")
    ):
        return True
    return None


def worker_database(base: str, worker: str) -> str:
    """Select only a pre-created database on the disposable CI service."""
    url = urlsplit(base)
    if (
        not re.fullmatch(r"gw[0-9]+", worker)
        or url.scheme != "postgresql+asyncpg"
        or url.hostname != "127.0.0.1"
        or url.port in {None, 5439}
        or url.path != "/thytrader_ci_test"
        or url.query
        or url.fragment
    ):
        raise pytest.UsageError("Expected an xdist worker and the local CI database")
    return url._replace(path=f"{url.path}_{worker}").geturl()


def pytest_configure(config: pytest.Config) -> None:
    """Set both test URLs before collection. Leave application Settings unconfigured."""
    worker = os.environ.get("PYTEST_XDIST_WORKER")
    if worker is None:
        if not config.option.collectonly and not config.getoption("numprocesses", default=0):
            raise pytest.UsageError("CI suites require pytest-xdist workers")
        return
    database = worker_database(os.environ.get("THYTRADER_CI_DATABASE_URL", ""), worker)
    os.environ["THYTRADER_TEST_DATABASE_URL"] = database
    os.environ["THYTRADER_INTEGRATION_DATABASE_URL"] = database
