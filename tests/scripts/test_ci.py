"""Guard the CI partition and worker database contract."""

from __future__ import annotations

from collections import Counter
from pathlib import Path

import pytest
import yaml

from tests import ci

_WORKFLOW = Path(__file__).resolve().parents[2] / ".github/workflows/ci.yml"
_DATABASE = "postgresql+asyncpg://127.0.0.1:5432/thytrader_ci_test"


def test_every_suite_runs_once_and_new_files_have_a_home() -> None:
    """Every selector needs one matrix leg and all unclassified files go to core."""
    jobs = yaml.safe_load(_WORKFLOW.read_text(encoding="utf-8"))["jobs"]
    matrix = jobs["pytest"]["strategy"]["matrix"]["include"]
    assert Counter(item["suite"] for item in matrix) == Counter(ci.SUITES)
    assert all(item["workers"] > 0 for item in matrix)
    tests = Path(__file__).resolve().parents[1]
    assigned = {ci.suite_for(path.relative_to(tests)) for path in tests.rglob("test_*.py")}
    assert assigned == set(ci.SUITES)
    assert ci.suite_for(Path("new_package/test_new.py")) == "core"
    assert ci.suite_for(Path("test_top_level.py")) == "core"
    assert ci.suite_for(Path("persistence/test_migration_new.py")) == "migrations"


def test_ci_worker_databases_are_distinct() -> None:
    """Match the names created by the PostgreSQL setup step."""
    assert ci.worker_database(_DATABASE, "gw0") == f"{_DATABASE}_gw0"
    assert ci.worker_database(_DATABASE, "gw1") == f"{_DATABASE}_gw1"


@pytest.mark.parametrize(
    ("url", "worker"),
    [
        ("", "gw0"),
        (_DATABASE.replace("5432", "5439"), "gw0"),
        (_DATABASE.replace("127.0.0.1", "example.invalid"), "gw0"),
        (_DATABASE.removesuffix("_ci_test"), "gw0"),
        (_DATABASE, "master"),
    ],
)
def test_ci_worker_databases_fail_closed(url: str, worker: str) -> None:
    """No fallback to a missing, shared or non-test database."""
    with pytest.raises(pytest.UsageError):
        ci.worker_database(url, worker)
