# Architecture Overview

## System shape

ThyTrader is a modular monolith deployed as multiple supervised processes. Domain packages share one
repository and release lifecycle, while API and worker processes provide fault and scaling boundaries.

The [eight operator skills](../../skills/README.md) are the primary interface for agents
([ADR 0030](../decisions/0030-agent-e2e-primary-surface.md)). The SvelteKit workstation and
HTTP clients use the same loopback FastAPI service. The browser polls for changes.
ThyTrader connects to Coinbase for trading and market data. It does not expose a WebSocket
server to clients.

| Process | Responsibilities |
| --- | --- |
| SvelteKit | Serves the workstation and proxies browser requests to the API. |
| FastAPI | Validates requests, checks installation credentials for mutations in production, records intent and serves reports. |
| Portfolio worker | Takes balance snapshots and mirrors the Coinbase Financial Markets (CFM) account. |
| Market-data worker | Verifies and publishes candles, maintains the ticker feed and polls the CFM catalog and funding rates. |
| Research workers | Run backtests, studies, campaigns and portfolio replays on verified data. They have no exchange credentials. |
| Execution worker | Evaluates closed candles, checks risk, manages paper and live orders, reconciles fills and supervises portfolios, agent desks and safety alerts. |

PostgreSQL holds shared operational state and job coordination. The market-data worker publishes
immutable Parquet datasets for analysis with Polars and DuckDB. The workers run independently
of the browser.

Current venue support covers Coinbase Advanced Trade spot and standalone CFM futures strategies.
See [product scope](../product/vision.md#scope) and the decisions on
[market data](../decisions/0126-futures-instrument-catalog-read-only.md),
[account snapshots](../decisions/0127-cfm-futures-account-mirror.md),
[backtesting](../decisions/0128-futures-backtest-model.md),
[paper trading](../decisions/0129-paper-futures-books-and-shared-collateral-risk.md)
and [live futures](../decisions/0134-live-futures-order-path.md).

### Strategy runs

Each start uses a snapshot of the saved rules. A study or backtest never starts a bot.
Paper and live starts go through the runtime’s risk controls. Only a separately authorized
live deployment sends strategy orders to Coinbase.

![Backtest, paper and live runs branch independently from a saved strategy](../assets/strategy-runs.svg)

## Offline evidence companion

[Offline execution replay](live-execution-replay.md) ([ADR 0137](../decisions/0137-offline-live-execution-replay.md))
adds immutable as-seen input publication, in-memory execution/reconciliation replay and separate
entry-signal versus original-rule comparisons through `thytrader-replay`. It constructs no
application settings, real broker, network or database client and cannot send orders. Prospective
live-worker capture is explicitly opt-in, bounded and private; it starts after pre-bar preparation
and cannot recover missing past windows. Matching a signal comparison or external golden is not
full historical economics parity. Commands and capture/privacy limits are in the
[operator reference](../../skills/thytrader-runtime/references/live-execution-replay.md).

## Initial components

### Web application

- SvelteKit, Svelte 5, and strict TypeScript ([ADR 0001](../decisions/0001-sveltekit-frontend.md)).
- Desktop-first responsive interface. Shared workstation chrome lives in the root layout, so route
  pages render body content only (a compact `PageHead` plus the page)
  ([ADR 0079](../decisions/0079-four-destination-shell-agent-panel-palette-tokens.md)):
  - A left rail with four destinations (Home `/`, Strategies `/strategies`, Portfolio
    `/deployments`, Trade `/trade`) and a collapsible System group (Settings, Alerts, Audit log,
    Journal, Memory & why-trade). The rail collapses to icons on narrow desktop widths.
  - A per-strategy workspace layout at `/strategies/[id]` with stage routes Build (`/`), Test
    (`/test`), Run (`/run`), and Why (`/why`), and a sticky identity bar with the strategy's
    saved/validation state, shared through Svelte context (`web/src/lib/workspace/`)
    ([ADR 0080](../decisions/0080-per-strategy-workspace-build-test-run-why.md),
    [ADR 0082](../decisions/0082-strategy-root-mutable-strategies-auto-snapshots.md)). Build saves in
    place; results and bots show Current rules / Earlier edit against `current_fingerprint`.
    Bare `/research` hosts frozen campaigns and economic preflight. `/research?strategy=`,
    `/research?strategy_fingerprint=`, `/deploy`, old `?version=` links, and fingerprint deep links
    resolve the owning strategy and redirect, and `/backtests` resolves a result's owning strategy
    client-side. Pure view
    logic (snapshot comparison, library pipeline, live preflight, signal wording) lives in
    `web/src/lib/strategy-workspace.ts` and composes existing endpoints only.
  - A top bar with a breadcrumb, a ⌘K / Ctrl+K command palette (navigation only), an Agent toggle,
    and a theme toggle.
  - Global live chrome: a route that shows live exposure or composes a live order declares a live
    context (`declareLiveContext()` in `web/src/lib/live-context.svelte.ts`, released from its
    `$effect` cleanup). The shell then renders an amber `LIVE:` strip (icon plus text, in a polite
    live region) under the top bar and an inset frame around the main column. Used by live bot
    detail, Trade in Live mode, and the Run stage while the live-arm dialog is open.
  - Portfolio (`/deployments`) and bot detail (`/deployments/[id]`): paged inventory rows grouped
    Needs attention / Running / Paused / Stopped with an All / Paper / Live filter; header metrics
    from `web/src/lib/deployment-portfolio.ts` (never totalled across paper and live or across
    quote currencies; `—` when not computable). Bot detail composes header controls, four KPI cards,
    an Orders / Fills switch over the cursor-paged ledgers, and a shared `TradeReasonTimeline`
    (also used by the Why stage). Lifecycle dialogs share the native `ConfirmDialog` shell.
  - Trade (`/trade`): ticket plus a Review aside whose entry, loss-at-stop, and reward:risk use exact
    rational arithmetic (`web/src/lib/trade-review.ts`); live submits go through a `ConfirmDialog`
    with the real-orders checkbox.
  - An Agent side panel hosting `OperatorChatPanel`, the same component as `/chat`, on every route.
  - Design tokens: CSS custom properties in `web/src/app.css` for `:root` (dark) and
    `[data-theme='light']`. An inline boot script in `app.html` sets the theme before first paint.
    Components use tokens, never raw hex. Geist / Geist Mono are bundled locally.
- The UI is required and must stay capable; it is **not** the completeness bar for a new
  capability ([ADR 0030](../decisions/0030-agent-e2e-primary-surface.md)).
- TradingView Lightweight Charts (canvas) renders portfolio history and backtest equity. Portfolio gaps stay visible on a wall-clock time scale with no Y interpolation; backtest equity is labeled as mark-to-model research evidence. Market-data diagnostics stay non-charted.
- Backtest discovery discloses its newest-first page bound and deep-links an open immutable result with `?result=` (inline on the workspace Test stage, or standalone on `/backtests`). The audit trail UI labels its latest-50 bound so the page is not read as a complete archive.
- The browser never receives exchange secrets.
- Typed clients should be generated from FastAPI's OpenAPI contract where practical.

### API process

FastAPI owns the supported application interface. Its implemented surface is portfolio, portfolio-history,
market-data, worker-state, health, immutable backtest-result retrieval, and the bounded research mutation
contracts below:

- `GET /api/v1/strategies` pages the strategy library; `POST /api/v1/strategies` creates a strategy
  from a template with a server-owned identity; `GET` / `PUT` / `DELETE
  /api/v1/strategies/{strategy_id}` read, save (revision-guarded; invalid documents allowed with
  their validation), and hard-delete one strategy; `POST /api/v1/strategies/bulk-delete`,
  `POST /api/v1/strategies/{strategy_id}/clone`, and `POST /api/v1/strategies/import` cover bulk
  delete, clone, and import; `GET /api/v1/strategies/snapshots/{strategy_fingerprint}` reads one
  snapshot ([ADR 0082](../decisions/0082-strategy-root-mutable-strategies-auto-snapshots.md));
- `POST /api/v1/backtests` takes a `strategy_id`, snapshots the current definition, binds a verified dataset, publishes/reuses the exact research run, and invokes
  the single deterministic backtest model (`engine: "thytrader-backtest"`,
  [ADR 0083](../decisions/0083-unified-backtest-model.md));
- `GET /api/v1/research/backtest-model`, `GET /api/v1/research/templates`, `POST /api/v1/research/studies/plan`,
  `POST /api/v1/research/studies`, `GET /api/v1/research/studies`, and
  `GET /api/v1/research/studies/{study_fingerprint}` compose walk-forward / OOS / cross-market /
  sweep / WFO studies from that model and persist catalog rows
  ([research studies](research-studies.md));
- `/api/v1/research/campaigns` and `/api/v1/research/economics` manage frozen historical or
  prospective validation campaigns and read-only order economic preflight
  ([ADR 0109](../decisions/0109-research-publication-projections-and-campaigns.md)).
- `/api/v1/portfolios` composes portfolios (sleeves with capital weights, cash reserve, shared
  limits, manager settings, an append-only journal), runs async portfolio backtests that combine
  independently simulated sleeves alongside an optional `shared_account` replay sharing rolling
  spot fee turnover, exposure limits, and loss breakers
  ([ADR 0088](../decisions/0088-portfolio-model-and-portfolio-backtest.md),
  [ADR 0154](../decisions/0154-execution-parity-and-fee-replay.md)), deploys a portfolio as one bot
  per sleeve (start, pause, resume, stop, breaker reset), and carries the manager loop (proposals
  and the briefing). The execution worker supervises deployed portfolios each cycle and the entry
  gate applies their caps and latched breakers
  ([ADR 0091](../decisions/0091-portfolio-deployment-limits-and-manager-proposals.md)).
- `/api/v1/desks` manages paper and explicitly acknowledged live agent desks with `desk_allocations`
  risk reservations, wake journals, and discretionary book caps
  ([ADR 0147](../decisions/0147-agent-desk.md),
  [ADR 0148](../decisions/0148-live-agent-desks.md),
  [ADR 0152](../decisions/0152-desk-integrity-and-discretionary-paper-bars.md)).
- `POST /api/v1/deployments` starts a paper or live runtime for one `strategy_id` from a snapshot of its current definition; pause, resume,
  and stop are explicit subsequent calls. Create and closed-bar entries evaluate the risk-policy
  registry before persisting a new intent.
- `GET` / `PUT /api/v1/risk-policy` reads or publishes the effective `thytrader-risk-policy-v1`
  document. `PUT` requires durable PostgreSQL storage.
- `GET` / `PUT` / `DELETE /api/v1/credentials/coinbase` is write-only Coinbase Advanced Trade
  presence ([ADR 0053](../decisions/0053-workstation-ia-write-only-coinbase-credentials.md)). GET
  never returns secrets. Setting credentials does not arm live trading.
- The `thytrader-operator` CLI reads versioned diagnostics under `/api/v1/operator/`, including
  `GET /api/v1/operator/health`. Agents submit research through `thytrader-research`.
  In-app operator chat is `/api/v1/operator-chat` plus `/chat`
  ([ADR 0051](../decisions/0051-in-app-operator-chat.md)); it uses those same skill routes and is
  not Coinbase credential storage.
- `GET` / `PUT /api/v1/settings` is YAML non-secret settings including YOLO
  ([ADR 0055](../decisions/0055-yaml-settings-runtime-reloadable-yolo.md)). Secrets stay out.
  Bind address and dataset root remain env-at-boot.

A strategy is one mutable PostgreSQL row (`strategies`) guarded by a monotonically increasing
revision, so a stale browser cannot overwrite a newer save. Starts write content-addressed,
deduplicated `strategy_snapshots` rows; snapshots are never mutated. Bindings, run specs, results,
studies (plus the `research_study_strategies` link table), and research jobs reference
`strategies.strategy_id` with `ON DELETE CASCADE`; `deployments.strategy_id` uses `ON DELETE SET
NULL` and `deployments.strategy_name` is captured at start. Deleting a strategy is refused while any
of its deployments runs or is paused. Accepted deletion removes research evidence and portfolio
sleeves in one transaction and keeps both stopped paper and stopped live books (orders, fills,
positions, trade reasons, breaker latches, snapshot) detached
([ADR 0111](../decisions/0111-durable-risk-accounting-scopes.md)).

Paper and live share one execution worker and the same snapshotted strategy semantics. Live mode is the
arming action and requires Coinbase credentials, and standalone live CFM perp-style futures books
require an additional live-futures acknowledgement, explicit per-contract fee, and USD capital bound
through the CLI or HTTP ([ADR 0134](../decisions/0134-live-futures-order-path.md)). Demo mode can
paper-trade only. Coinbase order JSON from Advanced Trade REST v3 is the live ledger. Phase 13 shipped 5m live, trailing stops, native
brackets/OCO, and user-order WebSockets ([ADR 0036](../decisions/0036-phase-13-live-extras.md)).
On-demand discretionary orders are shipped
([ADR 0039](../decisions/0039-on-demand-discretionary-trades.md)).
The risk-policy registry ([ADR 0033](../decisions/0033-phase-10-risk-policy-registry.md)) carries
daily-loss and drawdown breakers, order-rate limits, and reference-price collars
([ADR 0050](../decisions/0050-daily-loss-drawdown-rate-collars.md)); fleet disarm, managed stop,
flatten, and rearm are separate consent-bound controls
([ADR 0117](../decisions/0117-truthful-inventory-and-fleet-controls.md)).
Every ingested venue granularity is a legal strategy, paper, live, discretionary, and HTF clock
([ADR 0040](../decisions/0040-venue-strategy-paper-live-htf-clocks.md)). Paper and live evaluate
`htf_filter` on last-completed complete-only HTF bars
([ADR 0041](../decisions/0041-paper-live-htf-filter-evaluation.md)). Optional per-indicator
timeframes overlay last-completed extra-TF bars onto the decision clock
([ADR 0042](../decisions/0042-per-indicator-timeframes.md)).

HTTP route handlers must remain thin. Exchange logic, risk evaluation, strategy evaluation, and persistence belong to domain/application services.

### Worker process

The continuously running workers together own:

- Coinbase market and user WebSocket sessions;
- strategy scheduling and evaluation;
- risk-policy evaluation;
- order intent, submission, monitoring, and reconciliation;
- synthetic trailing-stop state;
- recovery after restart;
- market-data ingestion and validation;
- health and audit events.

Core automation is not implemented with cron. Containers or a service manager supervise long-lived processes.

The `thytrader-worker` process records scheduled portfolio snapshots and runs the read-only CFM
futures account mirror ([ADR 0127](../decisions/0127-cfm-futures-account-mirror.md)). The
market-data worker is independently supervised and owns historical market-data ingestion and
publication, the public Coinbase ticker-feed lifecycle and feed-health evidence, and the five-minute
CFM futures catalog and hourly perp funding poller
([ADR 0126](../decisions/0126-futures-instrument-catalog-read-only.md)). Paper and live execution
run in `thytrader-execution-worker`, which polls closed venue candles over REST, evaluates the active
risk policy before new entries, talks to a paper broker or the Coinbase REST v3 spot and CFM
futures adapters, and supervises deployed portfolios, futures safety obligations, fleet alerts, and
agent desks ([ADR 0135](../decisions/0135-durable-futures-safety-obligations.md),
[ADR 0151](../decisions/0151-futures-evidence-shared-by-execution-and-reports.md),
[ADR 0153](../decisions/0153-worker-robustness-marks-leases-claims-runtime-state.md)). Pause
continues protective exit handling and fill matching while blocking new entries, and stop cancels
resting orders. The worker replays contiguous missed closed bars after downtime and pauses when the
latest bar is missing or gapped. Decision-window data-gap pauses clear automatically once the window
is whole again ([ADR 0146](../decisions/0146-data-gap-pauses-clear-themselves.md),
[ADR 0149](../decisions/0149-disproved-reconcile-faults-and-local-paper-orders.md)), while user
pauses and breaker latches stay manual. Sub-hour live books pause new entries when the authenticated
user-order feed is down and clear that feed-only pause on recovery. ATR trailing is durable on the position. Live protection after fill
rests one Coinbase `trigger_bracket_gtc` OCO when a target exists, or a `STOP_LIMIT` stop when
`take_profit` is `{"kind": "none"}`.
Every bar it processes for a strategy bot is journaled as one `thytrader-bar-decision-v1` row
(`bar_decisions`): outcome, reason, rule values versus thresholds, risk verdict, and linked orders.
Journaling is bounded in time, never blocks or changes trading, and is pruned by the worker
([ADR 0087](../decisions/0087-per-bar-decision-timeline.md)).

Market-data ingestion is already split into its own supervised process so its filesystem publication,
provider failures, and retry loop cannot overlap the portfolio-history worker. This is an operational
boundary within the modular monolith, not a microservice or trading-authority boundary.

### Research worker

Research compute never runs in the API process
([ADR 0092](../decisions/0092-research-worker-pool.md)). `thytrader-research-worker` (Compose
service `research-worker`) is a light supervisor that keeps `THYTRADER_RESEARCH_WORKER_COUNT`
worker processes alive (default 2). Each process claims one queued row at a time from
`research_jobs` (backtests, studies) or `portfolio_backtest_jobs` with `FOR UPDATE SKIP LOCKED`,
holds it under a lease its heartbeat thread renews, and writes progress and outcomes fenced by
that lease. A worker that dies leaves an expired lease; its row is re-queued (or failed as
`research_worker_lost` after the attempt limit). Processes recycle after a job count or RSS
growth. The API validates, plans, queues, and long-polls: a synchronous submit answers 201 when
the worker finishes within `THYTRADER_RESEARCH_SYNC_WAIT_SECONDS`, otherwise 202 with the job.
The worker has no Coinbase credentials and reads datasets read-only. Operator health reports
worker liveness, per-worker RSS, and queue depth.

### Storage

- **PostgreSQL:** configurations, strategies and their snapshots, runtime state, orders, fills, positions, risk state, jobs, and audit records.
- **Parquet:** immutable or append-oriented historical market datasets, partitioned by provider/product/timeframe/date as appropriate.
- **Polars:** primary dataframe/query engine in Python.
- **DuckDB:** ad hoc analytical SQL over Parquet and derived datasets.

Operational correctness must not depend on DuckDB or a dataframe remaining resident in memory.

## Domain boundaries

Expected durable boundaries include:

Packages under `src/thytrader/`:

- `exchanges`: provider-neutral account, market-data, and broker interfaces (Coinbase adapter inside);
- `market_data`, `market_data_worker`: normalized products, candles, ingestion, quality, retention;
- `strategies`, `evaluation` hold schemas, indicators, conditions, deterministic signal traces,
  mutable strategy storage, and snapshots.
- `trading` holds broker-neutral deployment, order, fill, ledger, exposure, economics, and sizing models.
- `backtest`, `research`, `research_worker` hold the unified backtest model, studies, campaigns, and jobs.
- `execution`, `execution_worker`, `replay` hold order intents, lifecycle, idempotency, protection,
  reconciliation, and offline execution evidence replay.
- `risk` holds composable pre-trade and runtime policies.
- `portfolio`, `portfolios`, `worker` hold account balances, history, CFM mirror, composed portfolios,
  sleeves, shared-account replay, and manager.
- `fleet_control`, `alerts` hold fleet disarm/stop/flatten/rearm and durable safety alerts.
- `operator`, `operator_chat`, `data_control`, `runtime_control`, `agent_orchestration`, `memory`,
  `agent_desk` hold the eight agent lanes and in-app operator chat.
- `api`, `persistence`, `credentials`, `security`, `observability` hold HTTP, storage, secrets, and health.

Dependencies should point toward stable domain abstractions. Coinbase-specific response objects must not leak throughout the system.

## Portability and deployment

### Development

- Python dependencies and commands through `uv`.
- SvelteKit through a pinned Node package manager and lockfile.
- Native processes for fast iteration.

### Supported installation

Docker Compose should provide:

- web, API, portfolio worker, market-data worker, execution worker, research worker, and
  PostgreSQL services;
- health checks and restart policies;
- migrations before service readiness;
- persistent volumes for PostgreSQL, Parquet, and required application state;
- an `.env.example` containing names and placeholders only;
- a setup command that validates configuration before startup.

Compose publishes ports on loopback. There is no supported public deployment profile.
See the [network boundary](../user/safety.md#network-exposure).

## Evolution to Rust

Rust is a future implementation option for measured hot paths such as feed handling, event processing, order-book simulation, or execution components. Extraction should occur only after profiling shows a material benefit. Stable message/domain contracts make that evolution possible; speculative microservices do not.

Internet-connected Coinbase trading should not be marketed as true HFT merely because a component is written in Rust. Exchange and network latency, data quality, execution design, and risk controls dominate.

## Projection-completeness diagnostics

Reporting consumes the durable fill-ledger predicates for unprojected owned inventory and
unsettled execution economics, not mutable mismatch text. It also rejects per-product occupancy
contradictions: an occupied runtime without its own position is unknown even with sibling inventory. Absent position rows and terminal
orders alone cannot certify flatness, aggregate PnL/equity/exposure, or protection recovery.
Unknown protection quantities are null, never an executable reconstruction. Readiness and
venue reconciliation separate storage-read completeness from economic completeness, name
affected deployments, and preserve independent quote/asset/order evidence. Bounded summaries
and focused product snapshots cannot certify complete shared-account accounting. This is
read-only derived reporting; it does not repair records, change risk policy, or grant orders.
Portfolio report views qualify current-run equity and residual exposure separately, using ledger
completeness rather than letting stored counters repair missing economics. Dependent totals are
nullable; recorded allocations/limits/baselines/history and independent resolved books/assets stay
visible. Report qualification never changes portfolio control, admission, or breaker policy.

## Account-read and audit diagnostics

[ADR 0108](../decisions/0108-account-read-and-audit-failure-evidence.md) keeps SDK errors
inside the Coinbase account adapter, which exposes provider-neutral typed read failures.
Operator reports disclose only operation, category and status. Reconciliation correlates
known WebSocket failures and connected events in its bounded audit window, retaining
all failures and leaving unknown order outcomes unresolved.

## Research reliability and frozen validation (ADR 0109)

Publication-integrity summary reads and bulk exports avoid full ledger/Parquet reads.
Shared fresh catalog observations preserve explicit product authority. New decision
records distinguish protective replacement identities and confirmed quantity coverage.
Read-only economic preflight and optional shared net-target entry guards expose fee
viability. Explicit execution stresses retain the unified engine; omitted profiles
retain original fingerprints. PostgreSQL campaigns freeze rules/windows/costs/gates,
atomically queue existing research jobs, and durably track prospective data readiness,
sample outcomes and deadlines through the existing research worker. No campaign
state grants runtime or order authority. See docs/user/research.md and skills/thytrader-research.
