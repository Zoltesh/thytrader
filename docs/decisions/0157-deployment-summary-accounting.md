# 0157. Verify deployment summaries before reporting closed trades

- Status: Accepted
- Date: 2026-12-14
- Amends [0153](0153-worker-robustness-marks-leases-claims-runtime-state.md) for HTTP deployment summaries.
- Relates to [0097](0097-runtime-parity-and-observability.md) and [0117](0117-truthful-inventory-and-fleet-controls.md).

## Context

Omitting historical rows from a response should not turn a closed round trip into zero
trades or make a settled paper book look open. Conversely, two fills may represent
two partial entries. Fill count alone cannot establish realized trades or flatness.

## Decision

The list and summary routes ask for a bounded accounting read. PostgreSQL checks the
size of each history and reads the book in one repeatable-read transaction. Up to 1,000
rows each of intents, orders, fills and funding qualify. A probe stops at row 1,001.
The in-memory adapter uses the same limits. Eligible reads use the existing ledger and
protection rules. Summary responses still omit historical rows. Only the single-book
route enriches a book with journal marks.

A larger history or an adapter without this read returns inventory and counts with
a null ledger. A flat phase alongside an outstanding order also fails verification.
The browser withholds the combined trade count when a ledger is unavailable.
Full detail remains available for complete history. Database failures propagate as
errors. These reads confer no execution authority and do not change risk checks.

Advisory readiness releases a stopped paper book's starting cash only with evidence
that it is settled. Keep running, paused, exposed, working, missing and unresolved
books in scope. A retired book in a different quote no longer makes capacity unknown.
Its history and daily-loss evidence remain available.

## Consequences

A list page can read more than inventory alone. It processes books individually and
bounds each history independently, including orders that never filled. Replaying every
history without a limit would make list work grow indefinitely. Using a separate count
and a later unguarded snapshot could mix revisions. Changing the generic inventory
projection would also change what other consumers infer from incomplete evidence.
