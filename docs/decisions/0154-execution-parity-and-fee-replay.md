# 0154. Executable orders, shared spot exposure and replay of rolling fee tiers

- Status: Accepted — amended by [0159](0159-spot-order-feasibility.md)
- Date: 2026-12-14
- Amends [0083](0083-unified-backtest-model.md), [0088](0088-portfolio-model-and-portfolio-backtest.md)
  and [0095](0095-sparse-markets-no-trade-bars-listing-floors.md).

## Context

A replacement could keep levels sized for an earlier price. A flat carry-forward candle
could supply the entire volume of a winning trade. A pending add could also outlive the
position it was meant to increase. These effects changed trade selection before any
comparison of fee assumptions. A constant discounted fee omits the turnover needed
to earn it and the cost when qualifying volume expires.

## Decision

Amend the unified simulator's submission key with `SIMULATION_SEMANTICS = "2026-12-14"`.
Resubmit affected research to obtain fresh evidence. Preserve historical publications
and the identity of their run, trace and result bytes.

- Backtest and paper prohibit maker fills on zero-volume intervals. Time, indicators,
  pending order expiry and valuation still advance. Marketable exits retain their rules.
- Reprice at the new maker limit with current ATR, sizing and admission checks. Cap the
  replacement at the unfilled remainder. Keep existing protection for filled inventory.
  A replacement is a fresh order for latency and fee purposes.
- Count open spot inventory at cost and working entry remainders against one strategy
  budget. A resting target blocks pyramid adds in research as in paper. Closing the
  parent cancels an outstanding add. Futures keep their separate margin bounds.
- Include fixed contract fees on both legs of an economic check. A stop is an executable
  price. Spread affects its trigger and gaps. A non-gap fill adds only adverse slippage.
  Readiness compares each paper product with the corresponding account fee schedule.
- Optional spot schedules age each qualifying fill out at 30 days. All decisions on the
  same close see one prior-volume quote. Resting makers retain their placement rate.
  A distinct terminal liquidation follows the last close. Each study window and passive
  benchmark begins with its own copy of the supplied history.
- Keep independent portfolio results. When explicitly requested or a volume schedule
  is present, replay the verified sleeves together on the union of their completed bar
  clocks. Share volume, gross exposure limits and latched loss breakers. Process ties
  in plan order, then product order. Preserve fixed allocations and reserve cash.
- Label the instrument behind a multi-product gross return when its identity is known.
  Separate time invested from average simultaneous positions. Retain the worst percentage
  drawdown's peak and trough in thinned study and portfolio charts. Withhold percentage-based
  ratios and annualized growth if any equity mark is non-positive.

## Consequences

The replay requires a second pass over verified candles. It does not reconstruct a venue
queue, share intrabar liquidity across independent orders, net opposing orders, or apply
the full account risk policy. Tier schedules are explicit research inputs. This model
assumes the simulated spot fills qualify, with no balance-based benefits or outside
turnover after the start. The guard uses the rates known at admission. The eventual
target can rest at a different rate.

## Alternatives considered

Repricing only the limit leaves the former risk geometry in place. Repricing a completed
trade list after the fact also misses how refusals change exposure, future signals and
turnover. The second pass uses the same order and fill functions as standalone runs.
