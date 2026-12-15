# 0159. Spot entry and exit size checks

- Status: Accepted
- Date: 2026-12-15
- Amends [0083](0083-unified-backtest-model.md),
  [0090](0090-research-correctness-optional-take-profit-diagnostics.md) and
  [0154](0154-execution-parity-and-fee-replay.md).

## Context

An entry at the venue's quote minimum can leave a position too small to sell at its stop.
Rounding down, reducing an order to fit shared exposure and filling only some lots can
each make this worse. A fixed template floor also blocks viable orders on some markets
while offering no exit assurance on others. Replacing a partially filled order farther
from the retained stop can spend the same risk twice.

## Decision

New spot templates set `min_quote_notional` to one quote unit. Existing documents keep
their explicit floor. Futures templates keep ten. Sizing still respects strategy risk,
cash, fees, maximum notional and exposure limits. Never increase size to meet a minimum.

Check the final, whole-lot quantity against the strategy floor and both venue minimums.
For spot, also check a half fill rounded down to whole lots (at least one indivisible lot)
against the venue base minimum and the quote minimum at the lowest of the entry, stop, its
tick-rounded protective limit and any target. The 5% adverse limit is a conservative
sizing assumption even with bracket protection. Require each add to pass independently.
Apply the check again after a budget or replacement clamp. Discretionary spot entries
(including desk requests) share the check. Existing inventory, protection, cancellations
and exits never wait for entry feasibility.

A replacement after a partial fill may use at most the remaining quantity times the
old distance to the retained stop divided by the new distance. Round down again.
This bounds price risk before fees. Follow cancelled same-product entry orders across
successive replacements. If newer fill evidence invalidates the previous quantity or
risk allowance, reduce the size or abandon the remainder. A later decision bar
that began after cancellation separates a fresh add. Where that evidence is missing,
an add directly after an abandoned partial can be treated as a continuation. An ordinary unfilled first entry
keeps fresh ATR sizing.

## Simulation and evidence

`execution_stress.spot_product_rules` optionally pins increments and minimums for every
traded spot product. Children of a study or portfolio can share one sorted catalog.
Missing coverage fails the simulation. An omitted catalog leaves continuous sizing in
place. The snapshot is part of the cost fingerprint and applies to the entire window.
It has no access to live venue settings. Advance `SIMULATION_SEMANTICS` to `2026-12-15`
and retain historical results without rewriting them.

The kernel uses the runtime spot sizer for pinned entries, adds and replacements.
Round stressed partials down to lots and count a zero-lot match as refused. A candle
partial still cancels its remainder. If the eventual exit falls below a pinned minimum,
fail the run, including at terminal liquidation. Shared-account replay uses the same
catalog. Results disclose `fixed_spot_product_rules`. A snapshot cannot establish
historical listing rules, order priority, available depth or actual fill fractions.

## Consequences and alternatives

Expect some formerly permitted entries to be skipped. Look for
`EXIT_BELOW_VENUE_MINIMUM` and `REPRICE_REMAINDER_UNCERTAIN` in runtime decisions.
Gaps and fills smaller than the assumed half can still strand inventory. Requiring
every possible one-lot partial to satisfy a venue quote minimum would disable most
divisible markets. Rounding up would violate the sizing budget. Fetching current
rules during a replay would make the outcome depend on when the replay ran.
