# Operator diagnostics API

## Offline replay companion (not an HTTP route)

`uv run thytrader-replay --help` discovers the file-only replay surface. Use
`inspect MANIFEST` for verified input identity/gaps, `run MANIFEST --format json|text` for
recomputed comparisons, `run MANIFEST --expected FILE` for external golden acceptance, and
`schema --kind package|manifest|report` for wire schemas. `export --input FILE --root DIR`
mutates local artifacts only and requires authorization for that private root; it cannot mutate
trading state. No `/api/v1/operator` replay route, capture-status report or capture-health alert
is introduced. Existing `runtime` cycle telemetry remains separate from capture timing.
Read the [canonical replay reference](../../thytrader-runtime/references/live-execution-replay.md)
for complete commands, meaningful exit codes, limits and privacy. Do not bypass this boundary by
querying the database or scraping logs to reconstruct missing as-seen input.

## HTTP diagnostics

All routes are `GET` under `/api/v1/operator`. They share application services with `thytrader-operator` and do not mutate orders, strategies, or deployments.

Base URL: the loopback API origin of this install, resolved as in the
[shared rules](../../README.md#shared-rules-every-lane). `--local` is an explicit store-backed
alternative, not an automatic fallback.

| Method | Path | Report kind |
|---|---|---|
| GET | `/api/v1/operator/health` | `health` |
| GET | `/api/v1/operator/configuration` | `configuration` |
| GET | `/api/v1/operator/exchange` | `exchange` |
| GET | `/api/v1/operator/market-data` | `market_data` |
| GET | `/api/v1/operator/data-catalog` | `data_catalog` |
| GET | `/api/v1/operator/data-health` | `data_health` |
| GET | `/api/v1/operator/products` | `products` |
| GET | `/api/v1/operator/futures-account` | `futures_account` |
| GET | `/api/v1/operator/futures-account/history` | `futures_account_history` (`?since=ISO&until=ISO`; `since` required with an offset, `until` exclusive and later; 422 otherwise) |
| GET | `/api/v1/operator/futures-books` | `futures_books` (paper and live futures books; one bot: `GET /api/v1/deployments/{id}/futures`) |
| GET | `/api/v1/operator/funding` | `funding` (`?product_id=BIP-20DEC30-CDE&hours=1..720`) |
| GET | `/api/v1/operator/indicators` | `indicators` |
| GET | `/api/v1/operator/strategies` | `strategies` |
| GET | `/api/v1/operator/performance` | `performance` |
| GET | `/api/v1/operator/risk` | `risk` |
| GET | `/api/v1/operator/reconciliation` | `reconciliation` |
| GET | `/api/v1/operator/runtime` | `runtime` |
| GET | `/api/v1/operator/monitor` | `monitor` |
| GET | `/api/v1/operator/studies` | `studies` |
| GET | `/api/v1/operator/trade-reasons` | `trade_reasons` |
| GET | `/api/v1/operator/decisions` | `decisions` |
| GET | `/api/v1/operator/support-bundle` | `support_bundle` |
| GET | `/api/v1/operator/portfolio` | `portfolio` |
| GET | `/api/v1/operator/fees` | `fees` |
| GET | `/api/v1/operator/portfolios` | `portfolios` |
| GET | `/api/v1/operator/readiness` | `readiness` |
| GET | `/api/v1/operator/venue-reconciliation` | `venue_reconciliation` |
| GET | `/api/v1/operator/alerts` | `alerts` |
| GET | `/api/v1/operator/fleet-health` | `fleet_health` (fleet entry readiness, 24 h decision-log blockers, open fleet alerts; ADR 0130) |

Query parameters:

- `market-data`: optional `product_id` matching spot `^[A-Z0-9]{2,20}-(?:USD|USDC|USDT)$` or a futures id `^[A-Z0-9]{2,6}-\d{2}[A-Z]{3}\d{2}-CDE$`, optional `timeframe` (`1h`, `5m`, `15m`, `30m`, `6h`, `1d`, `1m`, `2h`, or `4h`, default `1h`)
- `performance`: optional `result_fingerprint` (`sha256:` + 64 lowercase hex) or `deployment_id` (UUID)
- `runtime`: optional `deployment_id` (UUID)
- `trade-reasons`: optional `intent_id` (UUID) and/or `deployment_id` (UUID)
- `decisions`: optional `deployment_id` (UUID) or `strategy_id` (UUID) (neither pages every bot), repeated `outcome` (`entry_signal`, `no_signal`, `holding`, `exit`, `entry_blocked`, `skipped`, `error`), `limit` 1..200 (default 50), and `cursor` (the previous page's `payload.next_cursor`)
- `readiness`: optional `deployment_id` (UUID) or `portfolio_id` (UUID). Neither means the fleet. Advisory only; it does not publish or tighten risk policy.
- `fleet-health`: no query parameters. Read-only; evaluates the entry gate's fleet-wide checks now.
- `venue-reconciliation`: no query parameters. Read-only venue listing versus managed live books. It never cancels orders or flattens foreign holdings.

HTTP `200` means the diagnostics document was produced. Judge instance health from `overall_status`, not from the HTTP status code.

Worker components use PostgreSQL heartbeats (`portfolio_worker`, `market_data_worker`,
`execution_worker`, `research_worker`). Docker `/tmp` readiness files are not operator health.
The `execution_cycle` component grades the execution worker's newest cycle against its budget,
the interval plus 30 s (`CYCLE_SLOW`, `CYCLE_WITHIN_BUDGET`, `CYCLE_IN_PROGRESS`, `CYCLE_TIMING_MISSING`,
`CYCLE_TIMING_UNAVAILABLE`); `runtime.payload.execution_cycle` carries the phase, book and venue
timings (ADR 0131). Database health is an
engine ping when `THYTRADER_DATABASE_URL` is set (`DATABASE_UNCONFIGURED`, `DATABASE_ENGINE_MISSING`,
or `DATABASE_UNREACHABLE`).

If the CLI exits because of an application version mismatch, an ops-contract mismatch, or an agent route is missing (a generic `Not Found` 404, reported by the CLI as a stale Compose image) while `GET /health/ready` is 200, rebuild with `make run`. A 404 carrying its own detail is the route's answer (for example no record for that id), not a stale image. Package version `0.1.0` is not enough to prove the running image matches this CLI. Do not treat a printed report plus a stderr warning as success.

CLI equivalents are listed in `SKILL.md`. Process entry point: `thytrader-operator`.

ADR 0109 catalog observation and `protection_update` tracing: see `SKILL.md`.
