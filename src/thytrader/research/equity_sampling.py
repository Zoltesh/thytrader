"""Display sampling shared by portfolio charts and stitched research curves."""

from decimal import Decimal
from typing import Protocol


class _EquityMark(Protocol):
    """One timestamped chart value, already ordered by the caller."""

    @property
    def equity(self) -> str:
        """Return the exact quote balance at this mark."""
        ...


def sample_equity[Point: _EquityMark](
    points: tuple[Point, ...], max_points: int
) -> tuple[Point, ...]:
    """Keep endpoints and the worst percentage drawdown ahead of bucket extrema.

    With fewer than four slots there may be no lossless reduction. In that case
    preserve the original path, as both callers have historically done.
    """
    if max_points < 4 or len(points) <= max_points:
        return points
    required = {0, len(points) - 1, *_worst_drawdown_indexes(points)}
    selected = set(required)
    inner_last = len(points) - 1
    inner_count = inner_last - 1
    buckets = max(1, (max_points - 2) // 2)
    size = -(-inner_count // buckets)
    for start in range(1, inner_last, size):
        bucket = range(start, min(start + size, inner_last))
        low = min(bucket, key=lambda index: Decimal(points[index].equity))
        high = max(bucket, key=lambda index: Decimal(points[index].equity))
        selected.add(low)
        selected.add(high)
    while len(selected) > max_points:
        spare = [index for index in selected if index not in required]
        if not spare:
            break
        spare.sort(key=lambda index: (_redundancy(points, index, selected), index))
        selected.remove(spare[0])
    return tuple(points[index] for index in sorted(selected))


def _worst_drawdown_indexes(points: tuple[_EquityMark, ...]) -> frozenset[int]:
    """Indexes of the running peak and the trough of the worst percentage drawdown."""
    peak_equity = Decimal(points[0].equity)
    peak_index = 0
    worst = Decimal(0)
    pair: tuple[int, int] | None = None
    for index, point in enumerate(points):
        equity = Decimal(point.equity)
        if equity > peak_equity:
            peak_equity = equity
            peak_index = index
        if peak_equity <= 0:
            continue
        fraction = (peak_equity - equity) / peak_equity
        if fraction > worst:
            worst = fraction
            pair = (peak_index, index)
    if pair is None:
        return frozenset()
    return frozenset(pair)


def _redundancy(points: tuple[_EquityMark, ...], index: int, selected: set[int]) -> Decimal:
    """How close one kept mark is to another kept mark, so the nearer one drops first."""
    equity = Decimal(points[index].equity)
    others = [Decimal(points[other].equity) for other in selected if other != index]
    if not others:
        return Decimal(0)
    return min(abs(equity - other) for other in others)
