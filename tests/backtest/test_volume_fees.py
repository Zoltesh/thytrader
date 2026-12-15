"""Rolling spot discounts and execution stress are explicit research assumptions."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal

from pydantic import ValidationError
import pytest

from tests.backtest.test_kernel import _SIGNAL, _WARMUP, _bars, _candles, _run, _strategy, _with
from tests.backtest.test_submission import _request
from thytrader.backtest.kernel import simulate_backtest_with_diagnostics
from thytrader.backtest.submission import _execution_fingerprint
from thytrader.backtest.volume_fees import RollingFees, benchmark_rates
from thytrader.evaluation.models import CostAssumptions, VolumeFeeSchedule
from thytrader.evaluation.stress import ExecutionStress

_START = datetime(2026, 1, 1, tzinfo=UTC)
_DAY = timedelta(days=1)
_TIER = {"minimum_volume": "100", "maker_fee_rate": "0", "taker_fee_rate": "0.0005"}


def _costs(*, age: int | None = None) -> CostAssumptions:
    """Set one discount threshold with optional prior qualifying volume."""
    history = [] if age is None else [{"age_seconds": age, "notional": "100"}]
    return CostAssumptions(
        maker_fee_rate="0.001",
        taker_fee_rate="0.002",
        fixed_slippage_bps="0",
        volume_fee_schedule=VolumeFeeSchedule.model_validate(
            {"tiers": [_TIER], "history": history}
        ),
    )


def test_expiry_is_inclusive_and_only_recent_volume_survives() -> None:
    """Volume expires independently in trailing windows, including the initial history."""
    fees = RollingFees(_costs(age=86400), _START)
    original = fees.quote(_START)
    assert original.maker == 0
    fees.record(Decimal("50"))
    assert fees.quote(_START + _DAY * 29).tier == 0
    fees.record(Decimal("50"))
    assert fees.quote(_START + _DAY * 29).tier == 1
    assert fees.quote(_START + _DAY * 30).tier == 0
    assert original.tier == 1


def test_maker_rate_stays_locked_across_expiry_and_taker_requalifies() -> None:
    """Only a newly placed order can use a changed rate."""
    strategy = _strategy()
    spec = _run(strategy).model_copy(update={"costs": _costs(age=30 * 86400 - 7200)})
    result, diagnostics = simulate_backtest_with_diagnostics(spec, strategy, _candles())
    (trade,) = result.trades
    assert diagnostics.fee_tier_bars == (1, 1)
    assert trade.entry.fee_rate == "0"
    assert trade.entry.fee == "0"
    assert trade.exit.fee_rate == "0.0005"


def test_volume_from_completed_round_trip_discounts_only_later_orders() -> None:
    """Both entry and exit turnover accrue to the same account."""
    base = _strategy()
    strategy = _with(base, exits={**base.exits.model_dump(), "time_exit": {"max_bars_held": 1}})
    spec = _run(strategy, evaluation_hours=6).model_copy(update={"costs": _costs()})
    bars = _bars(*_WARMUP, _SIGNAL, *(("14", "15", "13", "14"),) * 6)
    result, diagnostics = simulate_backtest_with_diagnostics(spec, strategy, bars)
    first, second, *_ = result.trades
    assert first.entry.fee_rate == "0.001"
    assert second.entry.fee_rate == "0"
    assert first.exit.fee_rate == "0.0005"
    assert sum(diagnostics.fee_tier_bars) == 6


def test_benchmark_uses_its_own_volume() -> None:
    """The passive basket has its own turnover and holding period."""
    assert benchmark_rates(_costs(), _START, _START + _DAY, invested=Decimal(1000)) == (
        Decimal("0.002"),
        Decimal("0.0005"),
    )
    assert benchmark_rates(_costs(), _START, _START + 30 * _DAY, invested=Decimal(1000)) == (
        Decimal("0.002"),
        Decimal("0.002"),
    )


def test_quote_schedule_is_in_the_execution_key_and_validated() -> None:
    """The schedule changes run identity and must describe achievable spot discounts."""
    request = _request()
    updated = request.model_copy(update={"volume_fee_schedule": _costs().volume_fee_schedule})
    assert _execution_fingerprint(request, "USD") != _execution_fingerprint(updated, "USD")
    with pytest.raises(ValidationError, match="strictly increasing"):
        VolumeFeeSchedule.model_validate({"tiers": [_TIER, _TIER]})
    with pytest.raises(ValidationError, match="base rates"):
        CostAssumptions.model_validate(
            {**_costs().model_dump(), "maker_fee_rate": "0", "taker_fee_rate": "0"}
        )
    with pytest.raises(ValidationError, match="spot"):
        CostAssumptions.model_validate({**_costs().model_dump(), "fee_per_contract": "0.1"})


def test_volume_limit_applies_to_actual_entry_and_qualifying_notional() -> None:
    """The size of a partial fill determines how much volume can qualify."""
    strategy = _strategy()
    stress = ExecutionStress(max_entry_volume_fraction="0.1", entry_fill_fraction="0.5")
    costs = _costs().model_copy(update={"execution_stress": stress})
    spec = _run(strategy).model_copy(update={"costs": costs})
    result, _ = simulate_backtest_with_diagnostics(spec, strategy, _candles())
    (trade,) = result.trades
    assert trade.entry.quantity == "1"
    assert trade.entry.notional == "14"
    assert trade.exit.fee_rate == "0.002"


def test_a_resting_target_keeps_its_rate_when_the_entry_earns_a_discount() -> None:
    """A later tier may change taker economics but cannot reprice the working target."""
    strategy = _strategy()
    spec = _run(strategy, evaluation_hours=3).model_copy(update={"costs": _costs()})
    bars = _bars(
        *_WARMUP,
        _SIGNAL,
        ("14", "16", "13", "15"),
        ("15", "27", "14", "26"),
        ("26", "27", "25", "26"),
    )
    result, diagnostics = simulate_backtest_with_diagnostics(spec, strategy, bars)
    (trade,) = result.trades
    assert trade.exit.reason == "take_profit"
    assert diagnostics.fee_tier_bars == (2, 1)
    assert trade.exit.fee_rate == trade.entry.fee_rate == "0.001"
