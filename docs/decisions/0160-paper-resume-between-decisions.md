# 0160. Preserve manual paper resume between decisions

- Status: Accepted
- Date: 2026-12-18
- Amends [0115](0115-durable-safety-alerts-and-supervision.md) for paper pause retries.

## Context

A worker may poll hundreds of times between decisions. The durable failure alert stays open
until verified work resumes. Reapplying that alert on every poll can undo an operator's
paper resume before the next decision can prove recovery.

## Decision

Distinguish a pending failure from an already applied pause. A raised cycle records a
failure finding. Once supervision reads back the saved pause it records the worker's
`WORKER_CONSECUTIVE_FAILURES: entries paused after ` note on the same alert without
increasing its count. Only that recorded pause for the same running paper deployment
suppresses a duplicate pause. The worker never resumes a deployment itself.

An unobserved pause still fails closed. This includes a crash before the fenced write
and a resume before the worker has observed its own pause. A new failed cycle replaces
the note and triggers another pause if the threshold still holds. Keep the incident
and count until the existing verified recovery checks succeed. Live pauses, breaker
latches, lease checks, exits and reconciliation retain their existing rules.

## Consequences

Operators can resume paper between candles after checking the alert detail. A change
to the generated pause note must preserve its identifying prefix or older notes will
conservatively trigger another pause. Clearing alerts on resume would lose evidence and
reset the failure count without a successful decision.
