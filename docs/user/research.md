# Research campaigns and economic checks

## Start with one comparison

1. In [Strategies → Test](operate.md#test), choose a saved strategy, a verified dataset
   and explicit evaluation dates. Run a baseline with a documented starting balance and fees.
2. Keep the same rule snapshot, dates and capital. Change one assumption, such as the taker
   rate. Compare net return, drawdown, costs and trade count. Inspect skipped entries too.
   Higher fees can change which trades pass the entry guard.
3. Use the [cost reference](../../skills/thytrader-research/references/execution-costs.md) for
   CLI or HTTP tests with rolling spot volume or limited fills. The browser’s fixed rates
   alone cannot model the path to a new tier. Futures instead use per-contract fees.
4. Reserve fresh data for validation. A parameter sweep ranks candidates on the data you
   gave it. A [walk-forward study](../architecture/research-studies.md) separates selection
   from evaluation. A prospective campaign freezes the rules before later data arrives.

For reproducibility, keep the strategy, dataset and result fingerprints alongside the cost
inputs. If a result predates the [execution corrections](../decisions/0154-execution-parity-and-fee-replay.md),
resubmit the run before comparing it with new results. Earlier publications keep their original
semantics.

## Frozen campaigns, prospective validation, and economic preflight (ADR 0109)

Use the research HTTP lane for these commands; `--local` is not supported. Creation
freezes rules and authorizes research children only. It never deploys or cancels orders.

| Task | Command |
| --- | --- |
| Freeze a campaign | `uv run thytrader-research create-campaign --file campaign.json --confirm` |
| List campaigns | `uv run thytrader-research list-campaigns --limit 20` |
| Inspect frozen intent and child evidence | `uv run thytrader-research show-campaign --campaign-id UUID` |
| Advance approved research now | `uv run thytrader-research refresh-campaign --campaign-id UUID --confirm` |
| Export small result projections | `uv run thytrader-research export-results --limit 100 [--cursor CURSOR]` |
| Calculate order economics | `uv run thytrader-research economics --file economics.json` |

Campaign JSON has `name`, `kind: historical|prospective`, UTC `deadline`, `gates`, and
`cases: [{key, request: BacktestStartRequest}]`. Every case requires explicit
`evaluation_start` and `evaluation_end`; supply a `strategy_id` and the usual capital
and cost fields. Omitted datasets bind only once, when complete verified data can
cover the frozen window and warmup. Optionally set a case's `strategy_fingerprint`
to an already frozen snapshot of that same strategy; otherwise creation snapshots
its current valid rules. Later strategy edits never retune a campaign.

Gates are `minimum_trades` (default 10), `minimum_net_return_fraction` (default 0;
return must strictly exceed it), and `maximum_drawdown_fraction` (default 0.15).
A prospective case must begin at or after freezing. The existing research worker
advances approved campaigns automatically: `waiting_for_data` → `queued` → `running`
→ `passed`, `failed_gate`, `insufficient_sample`, `failed`, or `expired`. Passing is
research evidence, not permission to trade. Missing future candles never count as
validation; expired or undersampled cases never pass. Concurrent refreshes and
restarts queue one child identity per case. A failed child is retained; review it
before creating a replacement campaign.

Read/download one frozen report at `GET /api/v1/research/campaigns/{id}` and
`GET /api/v1/research/campaigns/{id}/export` (CSV). The UI is `/research`, linked from
Backtests, and offers campaign creation, status, CSV downloads, and economic preflight.

Economic preflight JSON uses `side`, `entry_price`, `quantity`, `stop_price`, optional
`target_price`, `maker_fee_rate`, `taker_fee_rate`, optional `fixed_slippage_bps` and
`spread_bps`. `POST /api/v1/research/economics` is read-only. It reports both entry and
exit fees, maker break-even, net TP return/PnL and stressed taker stop PnL. For futures
supply `contract_size` and `fee_per_contract` in the API request. Enter base units for
`quantity`. Both the target guard and preflight include the fixed charge on each side.
A non-gap stop applies slippage to the executable stop price. Spread affects when it
triggers. These estimates cannot authorize an order.
This read-only POST still requires installation authentication (and browser CSRF).
The CLI sends the credential automatically; calculation does not require `--confirm`.

An optional strategy field `entry.economic_guard: {minimum_net_target_return_fraction:
"0.002"}` uses the same net maker-target calculation in backtest, paper and live.
Absent means existing behavior and fingerprints remain unchanged. An enabled guard
requires a target and sufficient net return after both maker fees (plus both fixed per-contract
fees on futures). Refused entries record `net_target_below_minimum` in backtest diagnostics and
`NET_TARGET_BELOW_MINIMUM` in the runtime decision journal without creating an order. Live also requires
a current fee profile (`ECONOMICS_FEE_UNAVAILABLE` otherwise). Paper uses its declared
fee schedule. The guard does not bypass risk, venue sizing, or stop checks.
Replacement entries recheck the guard. Live repricing carries the observed fee tier;
a simulated reprice below the net hurdle expires the pending entry.

Backtests and studies accept optional `execution_stress` with `entry_latency_bars`
(additional completed bars before activation, 0–100), `maker_penetration_bps`
(0–1000, entries and targets), `entry_fill_fraction` and the spot-only
`max_entry_volume_fraction` (each greater than 0 and at most 1). Repricing restarts
latency. Active waiting begins after latency. A partial entry fills once at its limit
and cancels the remainder. Spot requests can add a `volume_fee_schedule` so placement
rates follow a rolling 30-day volume history. Use the base rates for a fixed-cost
comparison. These are recorded simulation inputs.

When results show **Fixed spot increments and minimums**, the run supplied a product
catalog through the CLI or HTTP. The same increments and minimums apply on every date.
The entry funnel can show that half an order would be too small to exit. Without a
catalog the simulator allows continuous spot sizes. Compare runs with the same rules.

Default result summary reads and `export-results` verify publication/source digests
inside PostgreSQL without loading trade/equity arrays or historical Parquet.
`verification_scope: publication` explicitly distinguishes this from `detail=full`
artifact verification. Old publications may lack derived `metrics`; their warnings
say so. Fetch `/metrics` or the full result when that detail is needed. General bulk
export uses the existing offset cursor, so new concurrent publications can shift
pages; campaign reports pin child identities and are stable for that manifest.

## Research reliability and protection tracing (ADR 0109)

`products` reports `catalog_fingerprint` and UTC `catalog_observed_at` for its shared
30-second catalog observation. Authoritative product rows precede inferred aliases;
a disabled explicit row stays disabled. A watch mutation verifies an omitted product
through direct provider lookup when supported. Unverifiable refreshes fail closed,
without silently extending stale catalog authority. Read the data skill for mutations.

New bar decisions include optional `protection_update`: canceled and current order
IDs, prior/current stop, target, working coverage and position quantities, and
`fully_covered`. Only confirmed OPEN order remainders count toward coverage; UNKNOWN
or PENDING replacements do not prove coverage. Protective churn retains holding/exit
classification rather than being mistaken for a canceled entry. Legacy rows are
unchanged and may lack this trace. The runtime decision timeline displays the trace.
Read-only campaign/economic tools and bounded exports live in the research skill;
operator observation grants no research mutation or runtime/order authority.

## Reading a backtest

Backtest details show average simultaneous positions as a count and time invested as a
percentage when holdings overlap. For example, holding two positions for four of five bars
gives an average of 1.6 positions and 80% time invested. A multi-product gross buy-and-hold
comparison names the product whose prices were used. This can differ from the primary product.
The separate fee-aware benchmark includes trading costs.
Sharpe, Sortino, annualized volatility, CAGR and Calmar are unavailable if equity reaches
zero or becomes negative at any point in the simulation.

A spot result with a rolling fee schedule labels base rates in the cost header. Look at actual
modeled fees on individual fills. Futures runs reject `volume_fee_schedule` and record both rate
fees and `fee_per_contract` on each fill. The execution assumptions are available under **How
backtests simulate**. Confirmed no-trade bars advance timers and marketable exits while blocking
fills on resting entries, adds, and take-profits. Rerun older results involving such bars,
repricing, multiple products, pyramid adds, or fixed contract charges before comparing strategies. [Cost examples](../../skills/thytrader-research/references/execution-costs.md)
cover the optional JSON inputs.

## Closed-trade fee attribution

`cost_attribution` is a `thytrader-cost-attribution-v1` report outside canonical result
bytes. It contains `result_fingerprint`, `run_fingerprint`, its own
`attribution_fingerprint`, and `trade_count`. All amounts are exact decimal strings
in the strategy's quote currency:

- `fill_price_pnl_before_fees`: sum of recorded trade `gross_pnl`; modeled fill prices
  already include spread and slippage. Do not subtract either cost again.
- `entry_fees` and `exit_fees`: sums of recorded entry and exit fill fees.
- `net_pnl`: sum of recorded closed-trade net PnL.
- `accounting_residual`: net minus (before-fees PnL minus both fee totals).
- `summary_net_pnl_delta`: canonical summary net PnL minus closed-trade net PnL.

The simulator's Decimal64 arithmetic can leave small rounding differences, and perpetual futures
runs include `total_funding` in closed-trade `net_pnl` while `fill_price_pnl_before_fees`,
`entry_fees`, and `exit_fees` exclude funding. The last two fields disclose those differences
separately from fees. Summary `gross_profit`
and `gross_loss` group winning/losing **net** trade PnL and are not before-fee totals.

`uv run thytrader-research show-result --result-fingerprint sha256:…` and
`export-results --limit 100 [--cursor CURSOR]` include this field. New publications
record it in Alembic 0064's nullable metadata column. Bounded reads do not load trade
or equity arrays: legacy missing metadata is `null` with a warning, never zero.
`GET /api/v1/backtests/{fp}?detail=full`, operator `performance --result-fingerprint`,
and explicit `show-result --local` compute it from fully read evidence. A verified
republish fills missing metadata without replacing recorded attribution or changing
result fingerprints. The result UI shows all four totals and reconciliation details.
Stored reports with missing or placeholder attribution digests fail integrity validation.
No new CLI flags or trading authority are introduced.

On narrow screens, scroll inside the trade ledger and strategy result table to reach
their remaining columns. Ratio and reconciliation values wrap within their panels;
the displayed ledger quantities and report/export values retain their full precision.
