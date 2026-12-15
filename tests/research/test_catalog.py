"""Unit tests for the in-memory research-study catalog."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime

import pytest

from thytrader.research.catalog import (
    InMemoryResearchStudyCatalog,
    StudyCatalogIntegrityError,
    StudyCatalogNotFoundError,
    StudyCatalogSummary,
)


def _summary(*, fingerprint: str, kind: str = "oos_holdout") -> StudyCatalogSummary:
    """Build one catalog row for persistence tests."""
    return StudyCatalogSummary(
        study_fingerprint=fingerprint,
        request_fingerprint="sha256:" + "b" * 64,
        plan_fingerprint="sha256:" + "c" * 64,
        kind=kind,
        published_at=datetime(2026, 9, 16, tzinfo=UTC),
        product_id="BTC-USD",
        timeframe="1h",
        window_count=2,
        mean_oos_return_fraction="0.01",
        stitched_oos_available=False,
    )


def test_legacy_study_can_be_reindexed_only_after_exact_reproduction() -> None:
    """Reject a document mismatch before changing its lookup key or publication date."""
    catalog = InMemoryResearchStudyCatalog()
    old = _summary(fingerprint="sha256:" + "a" * 64)
    new = old.model_copy(
        update={"plan_fingerprint": "sha256:" + "d" * 64, "published_at": datetime.now(UTC)}
    )

    async def scenario() -> None:
        await catalog.persist(old, "original")
        with pytest.raises(StudyCatalogIntegrityError):
            await catalog.persist(new, "different")
        assert await catalog.find_by_plan_fingerprint(new.plan_fingerprint) is None
        await catalog.persist(new, "original")
        assert await catalog.find_by_plan_fingerprint(old.plan_fingerprint) is None
        assert await catalog.find_by_plan_fingerprint(new.plan_fingerprint) == "original"
        assert await catalog.list_summaries() == (
            old.model_copy(update={"plan_fingerprint": new.plan_fingerprint}),
        )

    asyncio.run(scenario())


def test_in_memory_catalog_finds_equivalent_plan_fingerprint() -> None:
    """Equivalent effective plans resolve to the stored canonical study."""
    catalog = InMemoryResearchStudyCatalog()
    fingerprint = "sha256:" + "1" * 64
    plan_fp = "sha256:" + "c" * 64
    summary = _summary(fingerprint=fingerprint).model_copy(update={"plan_fingerprint": plan_fp})

    async def _scenario() -> str | None:
        await catalog.persist(summary, f'{{"study_fingerprint":"{fingerprint}"}}')
        return await catalog.find_by_plan_fingerprint(plan_fp)

    canonical = asyncio.run(_scenario())
    assert canonical == f'{{"study_fingerprint":"{fingerprint}"}}'


def test_in_memory_catalog_lists_newest_first() -> None:
    """Newest published_at wins; fingerprints break remaining ties."""
    catalog = InMemoryResearchStudyCatalog()
    older = "sha256:" + "1" * 64
    newer = "sha256:" + "2" * 64
    first = _summary(fingerprint=older)
    second = first.model_copy(
        update={
            "study_fingerprint": newer,
            "published_at": datetime(2026, 9, 17, tzinfo=UTC),
            "kind": "parameter_sweep",
        }
    )

    async def _scenario() -> tuple[tuple[str, ...], tuple[str, ...]]:
        await catalog.persist(first, f'{{"study_fingerprint":"{older}"}}')
        await catalog.persist(second, f'{{"study_fingerprint":"{newer}"}}')
        rows = await catalog.list_summaries()
        filtered = await catalog.list_summaries(kind="parameter_sweep")
        return (
            tuple(row.study_fingerprint for row in rows),
            tuple(row.study_fingerprint for row in filtered),
        )

    listed, filtered = asyncio.run(_scenario())
    assert listed == (newer, older)
    assert filtered == (newer,)


def test_in_memory_catalog_rejects_conflicting_canonical_json() -> None:
    """Repeating a fingerprint with different bytes is an integrity failure."""
    catalog = InMemoryResearchStudyCatalog()
    fingerprint = "sha256:" + "c" * 64

    async def _scenario() -> None:
        await catalog.persist(_summary(fingerprint=fingerprint), '{"a":1}')
        with pytest.raises(StudyCatalogIntegrityError, match="integrity"):
            await catalog.persist(_summary(fingerprint=fingerprint), '{"a":2}')
        with pytest.raises(StudyCatalogNotFoundError, match="not found"):
            await catalog.load("sha256:" + "d" * 64)

    asyncio.run(_scenario())
