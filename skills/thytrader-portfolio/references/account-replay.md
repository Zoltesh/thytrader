# Compare independent sleeves with a shared account

Use `--shared-account` for a fixed-rate replay. For variable rates, put only the
`volume_fee_schedule` object from [the cost example](../../thytrader-research/references/execution-costs.md)
in `tiers.json`. Put only the `execution_stress` object in `stress.json` if desired.

```sh
uv run thytrader-portfolio backtest --portfolio-id ID \
  --maker-fee-rate 0.004 --taker-fee-rate 0.006 --fixed-slippage-bps 5 \
  --shared-account --volume-fee-schedule-file tiers.json \
  --execution-stress-file stress.json --wait --confirm
```

HTTP clients can send `shared_account: true`, `volume_fee_schedule` and
`execution_stress` on `POST /api/v1/portfolios/{id}/backtests`. A fee schedule
automatically requests replay. The accepted plan freezes the portfolio limits.

`summary`, charts and per-sleeve contributions always describe the independent
allocations. `account_replay` reports separate `final_equity`, `total_net_pnl`,
`total_return_fraction`, `maximum_drawdown_fraction`, `total_fees` and `trade_count`.
`fee_tier_intervals` counts distinct combined closes at each tier, starting at the
base rate. Compare this second outcome with the baseline before drawing conclusions.

The replay processes all completed candles in time order and carries the last known
mark between closes. Ties use plan order, then product order. Each sleeve retains
its allocated cash. Reserve cash stays idle. Working orders and inventory at cost
share total and per-asset caps. A daily loss or peak drawdown trip sets `breaker`
to `daily_loss` or `drawdown` and cancels pending entries. New entries remain blocked
through the end of the run. Existing positions can exit. An absent or null breaker
means no trip. Loss checks use combined closing marks and terminal liquidation.
The replay leaves contrary orders separate and omits fleet clustering and beta gates.
