"""Display thinning must keep the worst percentage drawdown inside the point cap."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal

from thytrader.research.stitched_equity import (
    StitchedEquityPoint,
    downsample_stitched_points,
)

_START = datetime(2026, 1, 1, tzinfo=UTC)
_FINGERPRINT = "sha256:" + "c" * 64


def _path(*equities: str) -> tuple[StitchedEquityPoint, ...]:
    """Hourly stitched marks. The first mark is the path's starting cash."""
    return tuple(
        StitchedEquityPoint(
            candle_starts_at=_START + timedelta(hours=index),
            equity=equity,
            fold_index=0,
            result_fingerprint=_FINGERPRINT,
        )
        for index, equity in enumerate(equities)
    )


def _worst_fraction(points: tuple[StitchedEquityPoint, ...]) -> Decimal:
    """Peak-to-trough fraction on one ordered path."""
    peak = Decimal(points[0].equity)
    worst = Decimal(0)
    for point in points:
        equity = Decimal(point.equity)
        if equity > peak:
            peak = equity
        if peak > 0:
            worst = max(worst, (peak - equity) / peak)
    return worst


def test_tight_cap_keeps_the_worst_percentage_drawdown() -> None:
    """100 → 80 → 200 → 150 → 200 must not hide the 25% fall at four points."""
    points = _path("100", "80", "200", "150", "200")
    thinned = downsample_stitched_points(points, max_points=4)
    assert len(thinned) <= 4
    assert thinned[0] == points[0]
    assert thinned[-1] == points[-1]
    assert _worst_fraction(thinned) == _worst_fraction(points)
    assert Decimal("0.25") == _worst_fraction(thinned)
    assert any(point.equity == "150" for point in thinned)


def test_cap_holds_when_the_worst_trough_is_not_the_series_minimum() -> None:
    """A later 30% fall stays visible even if an earlier lower price is only a 10% fall."""
    points = _path("100", "90", "300", "210", "400")
    thinned = downsample_stitched_points(points, max_points=4)
    assert len(thinned) <= 4
    assert thinned[0].equity == "100"
    assert thinned[-1].equity == "400"
    assert _worst_fraction(thinned) == _worst_fraction(points)


def test_longer_paths_stay_inside_the_display_cap() -> None:
    """Bucket extrema plus the worst drawdown still respect the cap."""
    equities = [str(100 + index) for index in range(40)]
    equities[30] = "50"
    points = _path(*equities)
    thinned = downsample_stitched_points(points, max_points=8)
    assert 4 <= len(thinned) <= 8
    assert thinned[0] == points[0]
    assert _worst_fraction(thinned) == _worst_fraction(points)


def test_caps_below_four_keep_the_full_path() -> None:
    """The existing small-cap bypass is unchanged."""
    points = _path("100", "80", "200", "150", "200")
    assert downsample_stitched_points(points, max_points=3) == points
