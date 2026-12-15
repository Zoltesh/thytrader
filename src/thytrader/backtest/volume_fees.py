"""Quote a trailing spot fee ladder from executed volume, on the simulation clock."""

from __future__ import annotations

from bisect import bisect_right
from collections import deque
from dataclasses import dataclass
from datetime import timedelta
from decimal import Context, Decimal, localcontext
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from datetime import datetime

    from thytrader.evaluation.models import CostAssumptions

_WINDOW = timedelta(days=30)
# Rates and input amounts use at most 64 digits each. Carry guard digits so that
# adding and then expiring a large bucket cannot erase a smaller recent fill.
_VOLUME_CONTEXT = Context(prec=160)


@dataclass(frozen=True, slots=True)
class FeeQuote:
    """One immutable order-time snapshot. Tier zero is the base schedule."""

    tier: int
    maker: Decimal
    taker: Decimal


class RollingFees:
    """One ledger per research account. All amounts use the account's quote currency."""

    def __init__(self, costs: CostAssumptions, start: datetime) -> None:
        """Seed the window with explicitly aged pre-run volume, oldest first."""
        self._start = start
        self._now = timedelta()
        self._volume = Decimal(0)
        self._history: deque[tuple[timedelta, Decimal]] = deque()
        schedule = costs.volume_fee_schedule
        tiers = schedule.tiers if schedule else ()
        self._thresholds = tuple(Decimal(t.minimum_volume) for t in tiers)
        self._quotes = (
            FeeQuote(0, Decimal(costs.maker_fee_rate), Decimal(costs.taker_fee_rate)),
            *(
                FeeQuote(i, Decimal(t.maker_fee_rate), Decimal(t.taker_fee_rate))
                for i, t in enumerate(tiers, 1)
            ),
        )
        if schedule:
            for item in sorted(schedule.history, key=lambda row: -row.age_seconds):
                self._now = -timedelta(seconds=item.age_seconds)
                self.record(Decimal(item.notional))
            self._now = timedelta()

    def quote(self, at: datetime) -> FeeQuote:
        """Expire volume exactly thirty days old before quoting the next order."""
        elapsed = at - self._start
        if elapsed < self._now:
            raise ValueError("Fee observations must be chronological.")
        self._now = elapsed
        with localcontext(_VOLUME_CONTEXT):
            while self._history and self._history[0][0] <= elapsed - _WINDOW:
                self._volume -= self._history.popleft()[1]
        return self._quotes[bisect_right(self._thresholds, self._volume)]

    def record(self, notional: Decimal) -> None:
        """Only executed legs qualify. Combine simultaneous fills into one expiry bucket."""
        if not self._thresholds or notional == 0:
            return
        if notional < 0:
            raise ValueError("Qualifying volume cannot be negative.")
        with localcontext(_VOLUME_CONTEXT):
            self._volume += notional
            if self._history and self._history[-1][0] == self._now:
                notional += self._history.pop()[1]
            self._history.append((self._now, notional))


def benchmark_rates(
    costs: CostAssumptions, start: datetime, end: datetime, *, invested: Decimal
) -> tuple[Decimal, Decimal]:
    """Price a simultaneous taker basket separately from the strategy's trades."""
    ledger = RollingFees(costs, start)
    entry = ledger.quote(start).taker
    ledger.record(invested / (1 + entry))
    return entry, ledger.quote(end).taker
