"""Pre-trade size checks shared by spot entries. Never apply these to an exit."""

from __future__ import annotations

from decimal import Context, Decimal, localcontext
from typing import TYPE_CHECKING

from thytrader.trading.geometry import (
    EntrySkipReason,
    exit_order_side,
    protective_stop_limit_price,
)

if TYPE_CHECKING:
    from thytrader.market_data.models import MarketProduct
    from thytrader.trading.models import PositionSide


def spot_size_skip(
    *,
    quantity: Decimal,
    entry_price: Decimal,
    stop_price: Decimal,
    target_price: Decimal | None,
    side: PositionSide,
    product: MarketProduct,
    minimum: Decimal,
) -> EntrySkipReason | None:
    """Check the final order, then one half-fill rounded down to whole lots.

    A single lot cannot split further. Include the adverse protective limit and a
    short's lower target. Smaller fills or a gap can still leave unsellable dust.
    This guard never increases a quantity or withholds protection after a fill.
    """
    with localcontext(Context(prec=64)):
        notional = quantity * entry_price
        if notional < minimum:
            return EntrySkipReason.NOTIONAL_BELOW_MINIMUM
        step = product.base_increment
        if quantity <= 0 or quantity < product.base_min_size or quantity % step:
            return EntrySkipReason.QUANTITY_BELOW_VENUE_MINIMUM
        if notional < product.quote_min_size:
            return EntrySkipReason.NOTIONAL_BELOW_VENUE_MINIMUM
        protective = protective_stop_limit_price(
            cover_side=exit_order_side(side),
            stop_price=stop_price,
            price_increment=product.price_increment,
        )
        lowest = min(
            entry_price,
            stop_price,
            protective,
            target_price if target_price is not None else entry_price,
        )
        half = max(step, (quantity // (2 * step)) * step)
        if lowest <= 0 or half < product.base_min_size or half * lowest < product.quote_min_size:
            return EntrySkipReason.EXIT_BELOW_VENUE_MINIMUM
    return None
