"""Unit, validation, and simulator-parity tests for ``thytrader.trading.economics``."""

from __future__ import annotations

from dataclasses import replace
from decimal import Context, Decimal, localcontext

from fastapi.testclient import TestClient
from pydantic import ValidationError
import pytest

from tests.backtest import test_kernel_futures as futures_kernel
from tests.backtest.test_kernel import _SIGNAL, _WARMUP, _bars, _run, _strategy
from thytrader.api.app import create_app
from thytrader.backtest.kernel import simulate_backtest
from thytrader.config import Environment, Settings
from thytrader.trading.economics import (
    EconomicEntryGuard,
    EconomicPreflightRequest,
    economic_preflight,
    net_target_return,
    target_guard_allows,
)
from thytrader.trading.models import PositionSide


@pytest.mark.parametrize(
    ("side", "entry", "target", "fee", "fee_per_unit", "expected_pnl"),
    [
        (
            "long",
            Decimal("14"),
            Decimal("14.18"),
            Decimal("0.001"),
            Decimal("0.1"),
            Decimal("-0.04818"),
        ),
        (
            "short",
            Decimal("14"),
            Decimal("13.82"),
            Decimal("0.001"),
            Decimal("0.1"),
            Decimal("-0.04782"),
        ),
        (
            PositionSide.LONG,
            Decimal("100"),
            Decimal("102"),
            Decimal("0.001"),
            Decimal("0.5"),
            Decimal("0.798"),
        ),
        (
            PositionSide.SHORT,
            Decimal("100"),
            Decimal("98"),
            Decimal("0.001"),
            Decimal("0.5"),
            Decimal("0.802"),
        ),
    ],
)
def test_net_target_return_includes_both_fixed_unit_fees(
    side: PositionSide | str,
    entry: Decimal,
    target: Decimal,
    fee: Decimal,
    fee_per_unit: Decimal,
    expected_pnl: Decimal,
) -> None:
    """Per-unit fixed fees apply to both entry and exit legs in both directions."""
    if isinstance(side, PositionSide):
        actual = net_target_return(
            side=side, entry=entry, target=target, fee=fee, fee_per_unit=fee_per_unit
        )
    else:
        assert side in {"long", "short"}
        actual = net_target_return(
            side="long" if side == "long" else "short",
            entry=entry,
            target=target,
            fee=fee,
            fee_per_unit=fee_per_unit,
        )
    with localcontext(Context(prec=64)):
        expected = expected_pnl / entry
    assert actual == expected


def test_net_target_return_rejects_negative_fee_per_unit() -> None:
    """Fixed per-unit fees cannot be negative rebates."""
    with pytest.raises(ValueError, match="non-negative"):
        net_target_return(
            side="long",
            entry=Decimal("100"),
            target=Decimal("105"),
            fee=Decimal("0.001"),
            fee_per_unit=Decimal("-0.01"),
        )


@pytest.mark.parametrize(
    ("side", "target"),
    [("long", Decimal("14.18")), ("short", Decimal("13.82"))],
)
def test_target_guard_allows_blocks_when_fixed_fees_pull_return_below_floor(
    side: str, target: Decimal
) -> None:
    """A target clearing proportional fees alone fails once per-unit fixed fees are included."""
    guard = EconomicEntryGuard(minimum_net_target_return_fraction="0.005")
    typed_side = PositionSide.LONG if side == "long" else PositionSide.SHORT
    assert target_guard_allows(
        guard,
        side=typed_side,
        entry=Decimal("14"),
        target=target,
        fee=Decimal("0.001"),
    )
    assert not target_guard_allows(
        guard,
        side=typed_side,
        entry=Decimal("14"),
        target=target,
        fee=Decimal("0.001"),
        fee_per_unit=Decimal("0.1"),
    )
    wider_target = Decimal("14.35") if side == "long" else Decimal("13.65")
    assert target_guard_allows(
        guard,
        side=typed_side,
        entry=Decimal("14"),
        target=wider_target,
        fee=Decimal("0.001"),
        fee_per_unit=Decimal("0.1"),
    )


@pytest.mark.parametrize(
    ("side", "stop", "target", "expected_target_pnl", "expected_stop_pnl"),
    [
        ("long", "13.91", "14.18", "-0.04818", "-0.33182"),
        ("short", "14.09", "13.82", "-0.04782", "-0.33218"),
    ],
)
def test_preflight_applies_fixed_per_contract_fees_to_all_outputs(
    side: str,
    stop: str,
    target: str,
    expected_target_pnl: str,
    expected_stop_pnl: str,
) -> None:
    """Entry fee, break-even price, target PnL, and stop PnL all include contract fees."""
    request = EconomicPreflightRequest.model_validate(
        {
            "side": side,
            "entry_price": "14",
            "quantity": "1",
            "stop_price": stop,
            "target_price": target,
            "maker_fee_rate": "0.001",
            "taker_fee_rate": "0.002",
            "contract_size": "0.1",
            "fee_per_contract": "0.01",
        }
    )
    result = economic_preflight(request)
    assert result.entry_notional == "14"
    assert result.entry_fee == "0.114"
    assert result.net_target_quote_pnl == expected_target_pnl
    assert result.net_stop_quote_pnl == expected_stop_pnl
    assert result.target_clears_costs is False
    # Plugging maker_break_even_price back into net_target_return zeroes out net profit.
    break_even_net = net_target_return(
        side="long" if side == "long" else "short",
        entry=Decimal("14"),
        target=Decimal(result.maker_break_even_price),
        fee=Decimal("0.001"),
        fee_per_unit=Decimal("0.1"),
    )
    assert abs(break_even_net) < Decimal("1e-50")


def test_preflight_without_target_still_includes_fixed_fees_in_entry_and_stop() -> None:
    """Omitting target_price preserves fixed contract costs on entry fee and stop PnL."""
    result = economic_preflight(
        EconomicPreflightRequest(
            entry_price="100",
            quantity="0.5",
            stop_price="95",
            target_price=None,
            maker_fee_rate="0.001",
            taker_fee_rate="0.002",
            contract_size="0.1",
            fee_per_contract="0.05",
        )
    )
    assert result.entry_fee == "0.3"
    assert result.net_target_quote_pnl is None
    assert result.net_target_return_fraction is None
    assert result.target_clears_costs is None
    # 5 contracts * $0.05/side = $0.50 fixed round-trip + $0.05 entry rate + $0.095 stop rate.
    assert result.net_stop_quote_pnl == "-3.145"


def test_preflight_request_validates_contract_size_and_fee_per_contract() -> None:
    """Per-contract fee requires positive contract_size and stays within [0, 100]."""
    base = {
        "entry_price": "100",
        "stop_price": "95",
        "target_price": "110",
        "maker_fee_rate": "0.001",
        "taker_fee_rate": "0.002",
    }
    spot = EconomicPreflightRequest.model_validate(base)
    dumped = spot.model_dump(mode="json")
    assert "contract_size" not in dumped
    assert "fee_per_contract" not in dumped

    zero_fixed = EconomicPreflightRequest.model_validate(
        {**base, "contract_size": "0.1", "fee_per_contract": "0"}
    )
    contract_only = EconomicPreflightRequest.model_validate({**base, "contract_size": "0.1"})
    assert economic_preflight(zero_fixed) == economic_preflight(spot)
    assert economic_preflight(contract_only) == economic_preflight(spot)

    with pytest.raises(ValidationError, match="contract_size is required"):
        EconomicPreflightRequest.model_validate({**base, "fee_per_contract": "0.01"})
    with pytest.raises(ValidationError, match="contract_size is required"):
        EconomicPreflightRequest.model_validate({**base, "fee_per_contract": "0"})
    with pytest.raises(ValidationError, match="positive"):
        EconomicPreflightRequest.model_validate(
            {**base, "contract_size": "0", "fee_per_contract": "0.01"}
        )
    with pytest.raises(ValidationError, match="at most 100"):
        EconomicPreflightRequest.model_validate(
            {**base, "contract_size": "0.1", "fee_per_contract": "100.01"}
        )
    with pytest.raises(ValidationError):
        EconomicPreflightRequest.model_validate(
            {**base, "contract_size": "0.1", "fee_per_contract": "-0.01"}
        )


def test_preflight_and_simulation_agree_on_non_gap_long_stop_with_spread_and_slippage() -> None:
    """Non-gap long stop matches simulator exactly; spread does not shift executable stop fill."""
    strategy = _strategy()
    run = _run(strategy, evaluation_hours=3, slippage_bps="10", spread_bps="100")
    bars = tuple(
        replace(bar, volume=Decimal("10000"))
        for bar in _bars(
            *_WARMUP,
            _SIGNAL,
            ("14", "15", "13", "14"),
            ("14", "15", "7", "10"),
            ("10", "11", "9", "10"),
        )
    )
    (trade,) = simulate_backtest(run, strategy, bars).trades
    assert trade.exit.reason == "stop_loss"
    estimate = economic_preflight(
        EconomicPreflightRequest(
            side="long",
            entry_price=trade.entry.price,
            stop_price="8",
            target_price="26",
            quantity="1",
            maker_fee_rate=run.costs.maker_fee_rate,
            taker_fee_rate=run.costs.taker_fee_rate,
            fixed_slippage_bps=run.costs.fixed_slippage_bps,
            spread_bps=run.costs.spread_bps,
        )
    )
    simulated = Decimal(trade.net_pnl) / Decimal(trade.entry.quantity)
    assert abs(Decimal(estimate.net_stop_quote_pnl) - simulated) < Decimal("1e-12")
    assert estimate.net_stop_quote_pnl == "-6.037984"


def test_preflight_and_simulation_agree_on_non_gap_short_futures_stop() -> None:
    """Short futures non-gap stop matches simulator with spread, slippage, and contract fee."""
    strategy = futures_kernel._strategy(side="short", stop_multiple="1")
    bars = tuple(
        replace(bar, volume=Decimal("10000"))
        for bar in futures_kernel._bars(
            ("10", "11", "9", "10"),
            ("11", "12", "10", "11"),
            ("14", "15", "13", "14"),
            ("14", "15", "13", "14"),
            ("14", "18", "13", "16"),
            ("16", "17", "15", "16"),
        )
    )
    base_spec = futures_kernel._spec(strategy, hours=3, funding={"constant_rate": "0"})
    spec = base_spec.model_copy(
        update={
            "costs": base_spec.costs.model_copy(
                update={"fixed_slippage_bps": "10", "spread_bps": "100"}
            )
        }
    )
    (trade,) = simulate_backtest(spec, strategy, bars).trades
    assert trade.exit.reason == "stop_loss"
    assert spec.instrument_contract is not None
    # ATR(2) on bar 2 is (TR=2 + TR=4)/2 = 3.0 -> short stop is entry + 3 = 17.
    estimate = economic_preflight(
        EconomicPreflightRequest(
            side="short",
            entry_price=trade.entry.price,
            stop_price="17",
            target_price="10",
            quantity=trade.entry.quantity,
            maker_fee_rate=spec.costs.maker_fee_rate,
            taker_fee_rate=spec.costs.taker_fee_rate,
            fixed_slippage_bps=spec.costs.fixed_slippage_bps,
            spread_bps=spec.costs.spread_bps,
            contract_size=spec.instrument_contract.contract_size,
            fee_per_contract=spec.costs.fee_per_contract,
        )
    )
    assert abs(Decimal(estimate.net_stop_quote_pnl) - Decimal(trade.net_pnl)) < Decimal("1e-12")


def test_economics_http_endpoint_supports_and_validates_contract_fees() -> None:
    """POST /api/v1/research/economics accepts futures contract fee fields and rejects bad pairs."""
    settings = Settings(_env_file=None, environment=Environment.TEST, trust_boundary_enabled=False)
    with TestClient(create_app(settings)) as client:
        ok = client.post(
            "/api/v1/research/economics",
            json={
                "entry_price": "14",
                "stop_price": "13.91",
                "target_price": "14.18",
                "maker_fee_rate": "0.001",
                "taker_fee_rate": "0.002",
                "contract_size": "0.1",
                "fee_per_contract": "0.01",
            },
        )
        assert ok.status_code == 200
        body = ok.json()
        assert body["net_target_quote_pnl"] == "-0.04818"
        assert body["target_clears_costs"] is False

        bad = client.post(
            "/api/v1/research/economics",
            json={
                "entry_price": "14",
                "stop_price": "13.91",
                "target_price": "14.18",
                "maker_fee_rate": "0.001",
                "taker_fee_rate": "0.002",
                "fee_per_contract": "0.01",
            },
        )
        assert bad.status_code == 422
