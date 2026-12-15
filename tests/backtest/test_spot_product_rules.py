"""Pinned spot limits bind the simulation, independently for each traded product."""

from decimal import Decimal

from pydantic import ValidationError
import pytest

from tests.backtest.test_kernel import _SIGNAL, _WARMUP, _bars, _candles, _run, _strategy
from thytrader.backtest.kernel import (
    BacktestSimulationError,
    simulate_backtest,
    simulate_backtest_with_diagnostics,
)
from thytrader.evaluation.models import (
    CostAssumptions,
    ResearchRunSpecification,
    research_run_fingerprint,
)
from thytrader.evaluation.spot_rules import SpotProductRules
from thytrader.evaluation.stress import ExecutionStress
from thytrader.trading.geometry import EntrySkipReason
from thytrader.trading.sizing import SizedEntry, size_entry_or_skip


def _rules(product: str = "BTC-USD", minimum: str = "1") -> SpotProductRules:
    return SpotProductRules(
        product_id=product,
        price_increment="0.01",
        base_increment="0.1",
        quote_increment="0.01",
        base_min_size="0.1",
        quote_min_size=minimum,
    )


def _case(
    *rules: SpotProductRules, fraction: str = "1", volume: str | None = None
) -> ResearchRunSpecification:
    spec = _run(_strategy())
    stress = ExecutionStress(
        spot_product_rules=rules, entry_fill_fraction=fraction, max_entry_volume_fraction=volume
    )
    return spec.model_copy(
        update={"costs": spec.costs.model_copy(update={"execution_stress": stress})}
    )


def test_pinned_spot_entry_matches_runtime_and_lot_rounds_partial_fills() -> None:
    """ATR risk allows 16.666 units. Half of 16.6 means exactly 8.3."""
    live = size_entry_or_skip(
        strategy=_strategy(),
        cash=Decimal(10000),
        entry_price=Decimal(14),
        atr=Decimal(3),
        product=_rules().market_product(),
        fee_rate=Decimal("0.001"),
    )
    assert isinstance(live, SizedEntry)
    full = simulate_backtest(_case(_rules()), _strategy(), _candles())
    part = simulate_backtest(_case(_rules(), fraction="0.5"), _strategy(), _candles())
    assert Decimal(full.trades[0].entry.quantity) == live.quantity == Decimal("16.6")
    assert part.trades[0].entry.quantity == "8.3"
    assert part.summary.validity_limits is not None
    assert "fixed_spot_product_rules" in part.summary.validity_limits
    assert research_run_fingerprint(_case(_rules())) != research_run_fingerprint(
        _case(_rules(minimum="2"))
    )
    assert "spot_product_rules" not in ExecutionStress().model_dump(mode="json")


def test_strategy_signal_rejected_before_placement_when_exit_would_be_too_small() -> None:
    """A 232.40 entry has less than 64 quote remaining at the buffered half-fill stop."""
    result, d = simulate_backtest_with_diagnostics(
        _case(_rules(minimum="64")), _strategy(), _candles()
    )
    assert not result.trades and not d.entries_rested
    assert d.skipped[0].reason == EntrySkipReason.EXIT_BELOW_VENUE_MINIMUM


def test_rejects_impossible_exits_after_volume_caps_or_terminal_gap() -> None:
    """No favourable omission of an already filled position under adverse execution."""
    with pytest.raises(BacktestSimulationError, match="below pinned"):
        simulate_backtest(_case(_rules(minimum="2"), volume="0.01"), _strategy(), _candles())
    bars = _bars(*_WARMUP, _SIGNAL, ("15", "30", "10", "10"), ("0.05", "1", "0.01", "1"))
    with pytest.raises(BacktestSimulationError, match="below pinned"):
        simulate_backtest(_case(_rules()), _strategy(), bars)


def test_rules_cannot_be_silently_used_for_another_market() -> None:
    """A mismatched or incomplete catalog is an input error."""
    with pytest.raises(BacktestSimulationError, match="traded products"):
        simulate_backtest(_case(_rules("ETH-USD")), _strategy(), _candles())
    for invalid in ((), (_rules(), _rules()), (_rules("ETH-USD"), _rules())):
        with pytest.raises(ValidationError):
            ExecutionStress(spot_product_rules=invalid)
    for bad in ("0", "-1", "1e-5", "NaN", "0.00000000000000000001"):
        with pytest.raises(ValidationError):
            _rules(minimum=bad)
    with pytest.raises(ValidationError, match="spot_product_rules"):
        CostAssumptions.model_validate(
            {**_case(_rules()).costs.model_dump(), "fee_per_contract": "0.1"}
        )
