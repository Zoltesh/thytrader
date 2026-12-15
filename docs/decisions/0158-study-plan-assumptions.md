# 0158. Bind study reuse to execution and selection assumptions

- Status: Accepted
- Date: 2026-12-14
- Amends [0073](0073-durable-research-jobs.md) for plan reuse.
- Relates to [0083](0083-unified-backtest-model.md) and [0154](0154-execution-parity-and-fee-replay.md).

## Context

The catalog can return a whole study before any child backtest runs. A key based only on
the evaluated windows let a second fee scenario return the first scenario's trades. A
different selection metric could also inherit the previous winner.

## Decision

Keep the ordered windows, study kind and clock in the plan hash. Include the simulator
semantics, normalized starting balance and cost assumptions, including spread, slippage,
execution stress, rolling fee tiers and prior volume. Include the selection metric. The
planner computes this key once per plan. Jobs and catalog summaries use that value. Outer
bounds can still differ when the scheduled windows agree, as with an unused walk-forward
tail. Changing the key leaves the exact request hash and child simulation rules intact.

## Consequences

An old schedule-only key cannot satisfy a new lookup. Recompute the study on first use.
When the study ID and canonical bytes both match an old record, refresh only its derived
lookup key. The stored document, publication time and membership remain intact. Existing
studies remain readable by ID. Re-run older comparisons and check the child costs before
relying on them. Fee and stress variants over the same observations share one sample.

## Alternatives considered

Hashing the entire request would discard reuse across equivalent schedules. Validating
only the child backtest cache would leave the early return from the study catalog in place.
