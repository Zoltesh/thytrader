"""Compare simultaneous sleeves with and without account limits on synthetic spot bars."""

from __future__ import annotations

from decimal import Decimal
from typing import TYPE_CHECKING

import pytest

from tests.backtest.test_kernel import _SIGNAL, _WARMUP, _bars, _run, _strategy, _with
from tests.backtest.test_spot_product_rules import _rules
from tests.portfolios.test_combine import _A, _B, _plan, _planned
from thytrader.backtest.kernel import simulate_backtest
from thytrader.backtest.models import backtest_result_fingerprint
from thytrader.evaluation.models import VolumeFeeSchedule
from thytrader.evaluation.stress import ExecutionStress
from thytrader.portfolios.account_replay import replay_account
from thytrader.portfolios.combine import SleeveRun
from thytrader.portfolios.models import PortfolioLimits

if TYPE_CHECKING:
    from thytrader.market_data.models import Candle
    from thytrader.portfolios.backtest import SharedAccountReplay


def _replay(
    limits: PortfolioLimits, *, cycle: bool = False, stress: ExecutionStress | None = None
) -> SharedAccountReplay:
    """Two simultaneous orders are individually under the tier, jointly over it."""
    base = _strategy()
    strategy = (
        _with(base, exits={**base.exits.model_dump(), "time_exit": {"max_bars_held": 1}})
        if cycle
        else base
    )
    hours = 8 if cycle else 3
    bars = _bars(*_WARMUP, _SIGNAL, *(("14", "15", "13", "14"),) * hours)
    spec = _run(strategy, evaluation_hours=hours, slippage_bps="0")
    tier = {"minimum_volume": "300", "maker_fee_rate": "0", "taker_fee_rate": "0.0005"}
    schedule = VolumeFeeSchedule.model_validate({"tiers": [tier]})
    costs = spec.costs.model_copy(
        update={
            "volume_fee_schedule": schedule,
            "execution_stress": stress,
            "maker_fee_rate": "0.01" if cycle else "0.001",
            "taker_fee_rate": "0.01" if cycle else "0.002",
        }
    )
    spec = spec.model_copy(update={"costs": costs})
    result = simulate_backtest(spec, strategy, bars)
    product = strategy.instrument.product_id
    sleeves = tuple(
        _planned(key, product, "1h", "10000", "0.5").model_copy(
            update={"strategy_fingerprint": spec.strategy_fingerprint}
        )
        for key in (_A, _B)
    )
    plan = _plan(*sleeves).model_copy(
        update={
            "capital_quote": "20000",
            "cash_reserve_fraction": "0",
            "quote_currency": spec.capital.quote_currency,
            "evaluation_start": spec.evaluation.starts_at,
            "evaluation_end": spec.evaluation.ends_at,
            "costs": costs,
            "replay_limits": limits,
        }
    )
    runs = tuple(
        SleeveRun(s, result.run_fingerprint, backtest_result_fingerprint(result), result)
        for s in sleeves
    )

    class Candles:
        """Read the child fixture for the second pass."""

        def load_candles(self, content_fingerprint: str) -> tuple[Candle, ...]:
            """Refuse any input other than the planned series."""
            assert content_fingerprint == spec.dataset_fingerprint
            return bars

    return replay_account(plan, runs, [(spec, strategy)] * 2, Candles())


def test_replay_retains_each_childs_spot_minimum_from_the_shared_catalog() -> None:
    """A separate product in the catalog must neither block the child nor supply its rules."""
    stress = ExecutionStress(spot_product_rules=(_rules(minimum="1000"), _rules("ETH-USD")))
    replay = _replay(PortfolioLimits(), stress=stress)
    assert replay.trade_count == 0
    assert Decimal(replay.total_fees) == 0
    assert replay.fee_tier_intervals == (3, 0)


def test_replay_credits_both_entries_only_after_the_common_close() -> None:
    """Simultaneous entries pay base rates. Both terminal exits use the earned tier."""
    replay = _replay(PortfolioLimits())
    assert replay.fee_tier_intervals == (2, 1)
    assert replay.trade_count == 2
    assert Decimal(replay.total_fees) == pytest.approx(Decimal("0.7"))
    assert Decimal(replay.total_net_pnl) == pytest.approx(Decimal("-0.7"))
    assert replay.breaker is None


@pytest.mark.parametrize(
    "limits",
    [
        PortfolioLimits(max_per_asset_fraction="0.01"),
        PortfolioLimits(max_total_exposure_fraction="0.01"),
    ],
)
def test_working_orders_reserve_room_and_block_fictitious_discounts(
    limits: PortfolioLimits,
) -> None:
    """Only the first sleeve can reserve the shared 200. It cannot qualify alone."""
    replay = _replay(limits)
    assert replay.trade_count == 1
    assert replay.fee_tier_intervals == (3, 0)
    assert Decimal(replay.total_fees) == pytest.approx(Decimal("0.6"))


@pytest.mark.parametrize(
    ("limits", "expected"),
    [
        (PortfolioLimits(daily_loss_quote="0.1"), "daily_loss"),
        (PortfolioLimits(max_drawdown_fraction="0.0001"), "drawdown"),
    ],
)
def test_breaker_keeps_exits_and_blocks_reentry(limits: PortfolioLimits, expected: str) -> None:
    """Entry fees trigger a stop. Both trades close and no more can start."""
    assert _replay(PortfolioLimits(), cycle=True).trade_count > 2
    replay = _replay(limits, cycle=True)
    assert replay.breaker == expected
    assert replay.trade_count == 2
    assert Decimal(replay.maximum_drawdown_fraction) > 0
