"""Realistic small spot entries may clear an entry minimum but strand the exit."""

from dataclasses import replace
from decimal import Decimal

import pytest

from tests.trading.test_sizing import _product
from thytrader.execution.entry_sizing import _within_strategy_budget
from thytrader.strategies.authoring import create_template_strategy
from thytrader.trading.geometry import EntrySkipReason
from thytrader.trading.models import PositionSide
from thytrader.trading.sizing import SizedEntry, size_entry_or_skip
from thytrader.trading.spot_sizing import spot_size_skip


@pytest.mark.parametrize(
    ("units", "side", "target", "expected"),
    [
        ("0.01", "long", None, EntrySkipReason.EXIT_BELOW_VENUE_MINIMUM),
        ("0.023", "long", None, EntrySkipReason.EXIT_BELOW_VENUE_MINIMUM),
        ("0.024", "long", None, None),
        ("0.019", "short", None, EntrySkipReason.EXIT_BELOW_VENUE_MINIMUM),
        ("0.020", "short", None, None),
        ("0.024", "short", "75", EntrySkipReason.EXIT_BELOW_VENUE_MINIMUM),
        ("0.030", "short", "75", None),
        ("0.0245", "long", None, EntrySkipReason.QUANTITY_BELOW_VENUE_MINIMUM),
    ],
)
def test_partial_exit_can_clear_both_minima(
    units: str,
    side: str,
    target: str | None,
    expected: EntrySkipReason | None,
) -> None:
    """The adverse limit or a short's target can bind even if the trigger fits."""
    assert (
        spot_size_skip(
            product=replace(_product(), base_increment=Decimal("0.001")),
            minimum=Decimal(1),
            entry_price=Decimal(100),
            quantity=Decimal(units),
            side=PositionSide(side),
            stop_price=Decimal(90 if side == "long" else 120),
            target_price=None if target is None else Decimal(target),
        )
        is expected
    )


def test_respects_a_higher_explicit_floor_after_rounding() -> None:
    """A cap equal to ten does not fund an order worth only nine after lot rounding."""
    s = create_template_strategy()
    s = s.model_copy(update={"sizing": s.sizing.model_copy(update={"min_quote_notional": "10"})})
    assert (
        size_entry_or_skip(
            strategy=s,
            cash=Decimal(100),
            entry_price=Decimal(3),
            atr=Decimal("0.01"),
            product=replace(_product(), base_increment=Decimal(1)),
        )
        is EntrySkipReason.NOTIONAL_BELOW_MINIMUM
    )


def test_new_template_fits_small_balance_without_spending_more_risk() -> None:
    """Small balances still respect risk, reserved fees and the shared exposure cap."""
    s = create_template_strategy()
    cash = Decimal(55)
    order = size_entry_or_skip(
        strategy=s,
        cash=cash,
        entry_price=Decimal(100),
        atr=Decimal(1),
        product=_product(),
        fee_rate=Decimal("0.005"),
    )
    assert isinstance(order, SizedEntry)
    assert (
        Decimal(1)
        < order.notional
        <= cash * Decimal(s.portfolio_limits.max_strategy_exposure_fraction)
    )
    assert (order.entry_price - order.stop_price) * order.quantity <= cash * Decimal(
        s.sizing.risk_fraction
    )
    assert (
        _within_strategy_budget(order, room=Decimal("2.05"), strategy=s, product=_product())
        is EntrySkipReason.EXIT_BELOW_VENUE_MINIMUM
    )


def test_half_fill_checks_base_minimum_and_indivisible_lots() -> None:
    """One whole lot cannot split. Three lots at a two-lot minimum can strand one."""

    def check(lots: int, minimum: int) -> EntrySkipReason | None:
        return spot_size_skip(
            product=replace(_product(), base_increment=Decimal(1), base_min_size=Decimal(minimum)),
            side=PositionSide.LONG,
            minimum=Decimal(1),
            quantity=Decimal(lots),
            entry_price=Decimal(10),
            stop_price=Decimal(8),
            target_price=None,
        )

    assert check(1, 1) is None
    assert check(3, 2) is EntrySkipReason.EXIT_BELOW_VENUE_MINIMUM
    assert check(4, 2) is None
