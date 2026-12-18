# Operator report schema

Contributors regenerate the complete report models with
`uv run python scripts/export_operator_schema.py`; `--check` detects artifact drift after
integration. This imports typed contracts only and never opens a database or exchange session.
Operator agents read the committed schema, never regenerate it on a running installation.

## Live futures policy evidence (P2-3)

`risk.payload.futures` uses the complete shared policy model. In addition to the existing
paper and collateral fields it can contain:

- `live_enabled`: explicit boolean (unset is disabled, explicit false remains serialized);
- `live_capital_usd`: positive USD decimal string, separate from spot and paper envelopes;
- `product_allowlist`: up to 32 unique futures IDs (`CODE-DDMONYY-CDE`), required nonempty for
  live admission; a nonempty list also restricts paper futures;
- `live_derisk_margin_ratio`: decimal string in (1, 100], stored for the P2-4 monitor;
- `live_funding_drift_tolerance_usd`: positive USD decimal string, stored for the P2-6 alert.

These fields are omitted when unset and do not change old canonical policy fingerprints.
`max_order_contracts` remains optional: live admission uses one when unset, and caps both order
and position. There is no combined USD/USDC capital or loss figure. The future live gate compares
the declared reserve with (current + proposed USD initial margin) × haircut; USDT is unlinked.

Ops contract `thytrader-ops-contract-v113` advertises `live_futures_risk_policy` under
`futures_observations` and `live_futures_start` under `futures_order_paths` (the acknowledged
standalone live futures start, ADR 0134 P2-7; see the runtime skill). Alembic `0076` adds independent
`futures_derisk_pending` and `futures_flat_confirmation_after` to deployment/runtime and
futures-book payloads (ADR 0135). The former is a durable de-risk duty; a non-null timestamp
is a pending flat-verification lower bound, never a successful venue observation. Diagnostics
can change without clearing either duty. Restart/resume is not a manual-clear operation.
**This is policy evidence, not a start:** a live futures book exists only after the runtime
lane's acknowledged start (ADR 0134 P2-7), which these fields gate. Live CFM fleet-health runs the P2-3 minimum-contract probes; visibility is described below. To change
settings, use the confirmation-gated runtime lane's
[policy publication reference](../../thytrader-runtime/references/live-futures-policy.md),
then read back the fingerprint and complete block here. Operator never publishes policy.

## Staged futures safety alerts

Contract v96 adds health component `futures_live`: `OK` means no open futures alert,
not verified venue readiness; `FUTURES_ALERTS_UNAVAILABLE` means storage is missing or
unreadable. It fails on any critical futures alert and degrades on warning-only alerts.
The reason is the selected open alert code; detail gives the complete open-alert count.

The `alerts` envelope is unchanged. Worker-produced identities and clearing evidence:

| Code | Severity / subject | Clears only with |
|---|---|---|
| `FUTURES_ACCOUNT_UNKNOWN` | critical / `futures:live` | Fresh finite CFM margin plus the shared strict ownership/position proof, or authoritative removal of the managed scope |
| `FUTURES_MARGIN_LOW` | warning below 2× configured ratio, critical at/below ratio or pending de-risk / `futures:live` | Known recovered margin or confirmed flat managed scope without a pending duty |
| `FUTURES_POSITION_MISMATCH` | critical / `deployment:<id>` | Valid fresh exact contract/side match; accounting, fills, projection and resting-order evidence must permit comparison |
| `FUTURES_EXTERNAL_ON_MANAGED_PRODUCT` | critical / `product:<id>` | Complete fresh external-order absence plus a valid matching position |

Failed inventory observations apply no recovery checks. Explicit failed account reads
immediately raise durable blindness for managed books, including stopped-flat books with
pending duties or unresolved inventory. Never-observed evidence has a 180-second grace
from a durable obligation/creation lower bound; a known receipt uses its original timestamp.
Unknown reads cannot resolve existing alerts. A historical stopped-flat book without duties
needs no additional CFM read. Alert storage failure returns failed observation, not success.

Alerts, live book labels and reconciliation share a strict proof: exactly one managed
product owner, complete accounting and external orders, exact persisted intent/order/fill
identities, full signed applied ledger equality, and fresh post-fill-plus-five-second evidence.
A flat observation must also be strictly after its durable confirmation lower bound. Missing
intents, duplicate owners and partial listings remain unknown; later valid proof can recover.
Readiness explicitly reports `POSITION_COMPARISON_UNPROVEN` when its mirror cannot supply
that proof. Margin severity uses exact products, not the rounded display ratio; invalid or
inexact safety math reports `FUTURES_MARGIN_UNKNOWN`. Display math contains Decimal failures
without modifying the caller context. Durable alert IDs and watermarks are unchanged.

`FUTURES_ORPHAN_ORDER` is a warning one-off keyed by `orphan:<audit-event-id>` from an
existing confirmed cancellation event. The newest 500 audit rows are observed; replay uses
the event's timestamp and cannot increment occurrences or cancel again. It has no inferred
all-clear. `FUTURES_FUNDING_DRIFT` has no producer without authoritative settlement and
fully managed interval evidence. `live.funding_drift_status` is explicitly `unknown`, reason
`SETTLEMENT_PROVENANCE_UNAVAILABLE`; mirror deltas are not a settlement formula.

`futures-books.payload.books[]` includes persisted paper and live states.
`orderable` remains false. `live` is null for paper and an account-scoped object for live:
`observed_at`, `evidence_status`, `venue_contracts` (signed), `match_state` / `match_reason`,
`margin_ratio`, `available_margin_usd`, `buying_power_usd`, `initial_margin_usd`,
`reserve_currency`, `reserve_quote`, `reserve_required_usd`, `reserve_headroom_quote`,
`reserve_covers_current_margin`, `funding_accrued_usd`, `venue_funding_pnl_usd` and explicit
funding scope/drift metadata. Unknown, stale, future-dated or inexact evidence yields null.
Both `funding_total` and `live.funding_accrued_usd` use the same exact modeled sum.
An inexact/nonfinite/overflow total is `null`, with `funding` in `unknown`; neither field
substitutes a rounded total or zero or becomes settlement proof. A known empty ledger
remains `"0"`, and ordinary paper totals keep their exact values. HTTP list/detail and
validated CLI consumers share this nullable contract.
Held-book account recovery also requires an evaluable exact margin classification and
applicable live de-risk policy. I9 recovery is independent: matched positions do not certify
margin safety. Complete flat proof does not need a held-position margin threshold, but a
persisted de-risk duty still prevents low-margin recovery. Arithmetic failure in stopped
accounting leaves scope unknown rather than retiring the book.
The reserve is one quote currency under a declared peg, never USD added to USDC. The reserve
covers current margin; the P2-3 probe additionally checks proposed margin. Book equity uses
live allocation plus ledger equity, not the account total. Comparison does not clear duties.
`entry_blocks` carries actual gate reasons for minimum one-contract probes in both directions;
an empty list is not a live-start capability or approval of a particular strategy order. A
probe is priced only at a fresh venue mark of an open position (here and in the fleet-health
check; the journal close shown as `mark_price` is never an admission price). A flat book has
no position and so no mark: its probe runs every check that needs no price (funding overdue,
opt-in, binding, occupancy, venue evidence, drift, external orders, contracts, venue state,
known balances, buying power above zero, the quote, a declared reserve, and the reserve
against the margin already held) and leaves only comparing a positive buying power and the
projected reserve against the entry's own margin to the real entry, which is sized at its own price. Every
probe also needs the live book's newest settled funding rate (`FUNDING_HISTORY_MISSING`, an
evidence block) and runs the policy's futures caps for one contract: order contracts, gross
exposure already over its cap and the funding-rate cap (`FUTURES_EXPOSURE_EXCEEDED` and
`FUTURES_FUNDING_RATE_EXCEEDED` are capacity, not alerted). Product exclusivity in the API and
operator comes from the CFM mirror's own futures order listing (ADR 0151): a mirror row whose
listing failed (`futures_open_orders:<reason>` in its read failures) leaves it unknown. `FUTURES_COLLATERAL_UNKNOWN` with "A fresh
positive mark is required" therefore means a book holding inventory (a position, or fills not
yet projected or settled) has no fresh venue mark.

Reconciliation futures rows carry `classification`, `deployment_id`, `book_contracts` and
`comparison_reason`. `managed_mismatch` adds critical `FUTURES_MANAGED_POSITION_MISMATCH`.
`managed_orders` requires exact persisted product/client/intent identity; `orders` contains
remaining venue rows, whose foreign classification is valid only when
`orders_classification_complete` is true. Partial reads and accounting gaps remain unknown.
Readiness adds `live_books` duties and `collateral_group` reserve/headroom; findings include
`FUTURES_LIVE_BOOKS`, `FUTURES_DERISK_PENDING`, `FUTURES_FLAT_CONFIRMATION_PENDING`,
`FUTURES_MANAGED_POSITION_MISMATCH`, `FUTURES_MARGIN_LOW` and reserve shortage. Fleet checks
add `live_futures` only to live CFM; every shared spot check remains unchanged.
The shipped ops contract is `thytrader-ops-contract-v113` and the schema revision is `0083`. `futures_order_paths` is `live_futures_start`. Alembic `0076` added the durable duty columns. Alembic `0083` stores the futures open-order listing used for product exclusivity.

## Portfolio value scope

`portfolio.payload.total_value` is the USD-pegged approximation of spot holdings;
`totals` keeps USD, USDC and USDT separate. The Home KPI, chart and holdings use this
same spot-only basis. Refreshing the UI does not write history; worker snapshots retain
the existing basis and cadence. Available-to-trade and risk capital are unchanged.

For an account comparison, read `futures-account` independently and inspect `observed_at`,
`stale`, `read_failures` and components before its balance fields: `total_usd_balance`,
`cbi_usd_balance`, `cfm_usd_balance`, `total_pending_transfers_amount` and
`daily_realized_pnl`. All are existing nullable USD strings. The first is CFM-reported
cash, not whole-account equity; CBI cash and collateral can overlap spot evidence.
Pending transfers are reported as-is, not an inferred net addition, and daily PnL must
not be added to a balance as though it were separate capital. No authoritative
consolidated account total is currently exposed. Never add buying power or margin to
spot holdings. Null/failed evidence is unknown, not zero.

Portfolio pricing reads unique noncash currencies in sequential batches of at most 100
requested USD products using Coinbase List Products. No parallel shared SDK session
calls or fresh-mark cache are introduced. Each omitted product is resolved with the
existing individual lookup: only its explicit 404 proves an unsupported market.
Other failures fail the read. A cancellation starts no remaining batches; an already
running synchronous SDK request may finish within its existing transport timeout.

## Common envelope

Every JSON report includes:

- `schema_version`: `thytrader-operator-report-v1`
- `report_kind`: `health` \| `configuration` \| `exchange` \| `market_data` \| `data_catalog` \| `data_health` \| `products` \| `indicators` \| `strategies` \| `performance` \| `risk` \| `reconciliation` \| `runtime` \| `monitor` \| `studies` \| `trade_reasons` \| `decisions` \| `support_bundle` \| `portfolio` \| `fees` \| `portfolios` \| `readiness` \| `venue_reconciliation` \| `alerts` \| `funding` \| `futures_account` \| `futures_books` \| `fleet_health` \| `futures_account_history`
- `application_version`: ThyTrader package version
- `generated_at`: timezone-aware UTC timestamp
- `timezone`: `UTC`
- `overall_status`: `healthy` \| `degraded` \| `failed`
- `components[]`: `name`, `status`, `reason_code`, `detail`
- `redaction`: `secrets_redacted`, `raw_environment_omitted`, `account_identifiers_omitted`, `balances_omitted`. Most reports set all four true. The `portfolio` report sets `balances_omitted=false` so operators can read cash amounts without credentials. Account holdings also remain on `GET /api/v1/portfolio`. Deployment quantities live on `thytrader-runtime show` / `GET /api/v1/deployments/{id}`.
- `partial_result_warnings[]`
- `recommended_next_action`
- `payload`: report-specific object

`reason_code` matches `^[A-Z][A-Z0-9_]{0,63}$`.

`data_health` covers **all enabled watches** from the local published catalog. Its payload has
`inventory_complete`, `watched_count`, `attention_count` and `datasets[]`. Every row reports
`expected_closed_end`, `covered_ends_at` (exclusive closes), `tail_state` (`fresh`, `settling`,
`stale`, `missing`, `invalid`), `lag_seconds`, `missing_closed_bars`, `settlement_deadline`,
`watch_complete`, `island_complete`, `worker_status`, and `failure_code`. The latest expected
close is aligned to that row's timeframe; a daily midnight close is not stale merely because
hours have passed. Only one missing close inside the existing 120-second settlement grace is
`settling`; older tails are stale. Unavailable catalog evidence degrades the report and sets
`inventory_complete=false`, never an empty healthy inventory. A fresh tail does not prove
complete historical coverage or execution readiness. Home → Data health displays this
snapshot with an explicit refresh button ([ADR 0118](../../../docs/decisions/0118-watched-market-tail-health.md)).

`runtime_observability: capital_normalized_performance` adds
`performance_capital_quote` / `performance_maximum_drawdown_fraction` to
`deployment_capital_fields`. Read those nullable decimal strings in runtime `show UUID`'s
HTTP `capital` block. The first is the bot's pinned budget; the second retains its worst verified
drawdown through recovery/restart. Paper/live `payload.total_return_fraction` uses net PnL
divided by that budget. `payload.maximum_drawdown_fraction` combines fill-event marks, current
drawdown from the durable peak, and stored worker observations. Unknown positive capital or
missing marks leave percentages null. This is observed evidence, not a complete historical
candle equity curve ([ADR 0107](../../../docs/decisions/0107-capital-normalized-live-performance.md)).

### Performance valuation receipts

Ops contract v97 adds `runtime_observability: performance_valuation_receipts`.
Paper/live `books[]` retain open and flat/trade-only products. Each has `valuation`:

- `source: market_data_preview`: performance reobserves previews; this is **not** the
  journal-local position/portfolio mark (ADR 0098) or a last-worker equity refresh.
- `price`: exact candidate close, with UTC `candle_closed_at` (end, not start, of the
  candle) and `observed_at` (the preview's as-of time, not report generation time).
- `status`: `fresh`, `stale`, `empty`, `unavailable`, or `not_required`.
- `used`: true only when this fresh price actually marks this book's inventory. A
  stale receipt can contain a price but is never an accepted mark. Freshness does not
  certify accounting; unresolved local economics can also leave a fresh receipt unused.
- `reason_code`: `FRESH_MARK`, `STALE_MARK`, `EMPTY_PREVIEW`, `PREVIEW_UNAVAILABLE`,
  `NO_OPEN_INVENTORY`, or `ACCOUNTING_UNRESOLVED`.

The provider's `quality.is_stale` is authoritative; the existing quality age threshold
remains strictly greater than two candle intervals. Stale/missing required marks yield
`MISSING_MARK` and null current PnL, return, drawdown and exposure, with product-specific
warnings. `ACCOUNTING_UNRESOLVED` retains precedence when economics are incomplete.
Known `payload.realized_net_pnl`, `trade_count` and `total_fees` include recorded fills from
**all** products, including closed siblings of open inventory. Each product's fills are
folded independently before summing these statistics: different products are never one
fungible lot. Each book also has its own `realized_net_pnl` and `total_fees` (nullable when
unknown), plus its closed `trade_count`. Fees are already included in net PnL, so do not
subtract them again. These fields are not a complete-account certificate. No backtest
calculations change.

Existing open-book `total_net_pnl` projections share deployment cash and **MUST NOT be
summed**. Current deployment PnL/return/drawdown/exposure and open-book totals retain their
existing ledger semantics. Historical `total_net_pnl` is null in a mixed open/historical
set, avoiding a second representation of realized profit already in shared cash; use that
row's distinct recorded fields instead. Complete all-flat historical rows retain realized
`total_net_pnl` only when the exact sum equals deployment total PnL. Otherwise historical
totals are null with a `partial_result_warnings` explanation: non-fill cash, such as
applied funding, prevents a proven partition. Recorded realized PnL and fees are fill-only;
the unchanged deployment cash total can also include non-fill cash flows. CLI text and
the browser card display the warning without hiding the known cash total or fill facts.

Text CLI uses the neutral `Performance valuation channel: market_data_preview` header
and prints both aggregate and per-book closed trades, recorded realized PnL and paid fees.
The browser separates unknown current marked economics from recorded facts, preserving
null as unknown rather than zero. Failed performance requests label the full-detail
ledger fallback **journal-local**, never preview valuation.

Flat/trade-only books report `not_required`, `used: false`, null price and timestamps;
no preview is read for them. Empty successful reads have an observation time but no
price/close. Failed or unconfigured reads have no observation time. A later fresh read
recovers valuation without reusing a rejected price. Read the receipt status and `used`,
not just report `generated_at`, before describing a mark as current.

Performance `payload.currency` is the exact snapshot instrument quote (`USD`, `USDC`, or `USDT`) for strategy-backed reports, or the parsed product quote for discretionary deployments. It is `null` with a `partial_result_warnings[]` explanation when provenance cannot be established; never read a null as USDC or convert a USD amount by relabeling it. Performance `payload.mode` is `backtest`, `paper`, or `live`. Backtest metrics come from an immutable result. Backtest `payload.metrics` is the derived `thytrader-performance-metrics-v1` block (Sharpe, Sortino, Calmar, SQN, CAGR, annualized volatility, max consecutive losses, exposure fraction, mark-to-mark buy-and-hold) and does not change result fingerprints. Backtest `payload.window` (ADR 0094) states the evaluated bars: `timeframe`, `evaluation_start`, `evaluation_end` (exclusive; its bar's open liquidates what is held), `first_evaluated_bar`, `last_evaluated_bar`, `evaluation_bars`, `warmup_bars`, and `warmup_start`, derived from the result's run outside the fingerprinted result bytes (`null` for paper/live and when the run cannot be read). Two backtests are comparable only when their `evaluation_start` / `evaluation_end` match: omitted bounds start after each strategy's own warmup. Backtest performance carries no engine field: every result uses the single `thytrader-backtest` model; `total_spread_cost` is present only when the run used `spread_bps` stress. Paper/live metrics come from a fill ledger: `trade_count` is round trips, `total_net_pnl` / return / drawdown use recorded fills plus last-close marks for every open product book. `books[]` reports per-product recorded `trade_count`, `realized_net_pnl`, `total_fees`, non-additive `total_net_pnl` projections, and `mark_complete`; deployment-level `marked_exposure` and `mark_complete` aggregate across books. Open inventory without a mark leaves `total_net_pnl` null (`MISSING_MARK`) instead of inventing equity. Drawdown includes fill-event marks and durable worker observations, not a complete historical bar equity curve.

The `runtime` payload lists deployment identities plus risk and reconciliation findings, and
`execution_cycle` timing (ADR 0131; see below). It also
reports `user_order_feed` lifecycle state (`connected` / `stale` / `disabled`, timestamps) without
JWT material or order payloads. It omits cash, quantities, and order payloads. Each deployment
includes `kind` (`strategy` or `discretionary`) and optional strategy identity. Multi-instrument
deployments add `books[]`: `product_id`, `phase`, `side` (`null` when flat),
`protection_status` (`flat` \| `covered` \| `unprotected` \| `unknown`), `position_state`
(`flat` \| `entering` \| `open_protected` \| `open_unprotected` \| `open_unverified` \|
`exiting`), and `exit_in_flight` (boolean). Each deployment row carries the worst book's
`position_state` and `exit_in_flight` (`null` only when its books could not be read). The
`runtime` report derives them from each book's full accounting read (ADR 0153); if that read fails, rows use
the bounded summary and a book without certified accounting reads `open_unverified`. `phase`
stays the raw worker state; `pending_exit` includes resting TP/SL protection, which is
`open_protected` (ADR 0097). No quantities. Do not
treat the deployment-level `product_id` as the only open book
([ADR 0060](../../../docs/decisions/0060-multi-book-deployment-api.md)). The `strategies` payload
is `{strategies: [...], deployments: [...]}` ([ADR 0082](../../../docs/decisions/0082-strategy-root-mutable-strategies-auto-snapshots.md)).
Each `strategies[]` row is `strategy_id`, `name`, `revision`, `valid`, `current_fingerprint`
(`null` when the saved definition is invalid), `product_id` / `timeframe` (`null` when the saved
document lacks a usable value), and `updated_at`. There are no `drafts` or `publications` keys and
no version numbers. Deployment rows (here and in `runtime`) carry `strategy_id` (`null` for a
stopped paper or live book whose strategy was deleted), the snapshot `strategy_fingerprint`,
`strategy_name` (captured at start), and `strategy_deleted`. The `strategies` payload
uses the same `books[]` on each deployment row. `protection_status` is classified from verified
attached-child coverage and venue-visible resting exits, not inferred parent geometry
([ADR 0058](../../../docs/decisions/0058-protection-lifecycle-accounting.md)); an open paper book is
`covered` when its inventory economics are resolved, matching its `position_state`
([ADR 0098](../../../docs/decisions/0098-library-views-book-marks-portfolio-fills.md)). Each book also
carries `protection` ([ADR 0112](../../../docs/decisions/0112-quantitative-protection-evidence.md)):
coverage quantities (decimal strings, or null when inventory is unresolved), stop
side/geometry validity, `mechanism`, `venue_resting`,
`worker_dependent`, observed/verified time or null, and `reasons`. Live `covered` is a confirmed
OPEN matching stop, not a take-profit and not a pending or unknown order. Paper `covered` is
`mechanism: synthetic`. Each row also
reports `lifecycle_command` (`none` / `stop_new_entries` / `flatten` / `managed_shutdown`),
breaker latches (`daily_loss_latched`, `drawdown_latched`), optimistic `revision`,
`worker_lease_held` without cash or lease-holder identity, optional `ledger_mark_complete`, and
`open_book_count` without cash or quantities. Latches persist across pause.
`ledger_mark_complete` is false for unresolved economics or bounded summary accounting,
not a cash-only flatness certificate. Complete books require each needed mark; null means books
could not be read. Bounded summaries still expose known local position cover, but cannot prove
flatness for absent positions or aggregate PnL. Full `performance` reports use market-data closes;
`ACCOUNTING_UNRESOLVED` nulls dependent aggregate totals without inventing positions/marks.
Applied-but-unprojected owned fills and unsettled executions report `open_unverified` / `unknown`
with null protection quantities, surviving mismatch clearing and restart. Recorded fill metrics
are known-population statistics, not complete-account audits.
Default HTTP stop is managed shutdown; flatten is `POST /api/v1/deployments/{id}/stop?flatten=true`
or `thytrader-runtime stop UUID --flatten --confirm`. Latched breakers clear only through
`thytrader-runtime reset-breaker-latches UUID --confirm` /
`POST /api/v1/deployments/{id}/reset-breaker-latches` ([ADR 0064](../../../docs/decisions/0064-deployment-http-lifecycle-and-breaker-latch-reset.md)).
Live capital fields stay on `thytrader-runtime show` / `GET /api/v1/deployments/{id}` as the
`capital` block ([ADR 0065](../../../docs/decisions/0065-deployment-capital-accounting-http.md));
this operator payload still omits cash.

Portfolio exposure and runtime reserved buying power exclude orders with verified non-entry
intent purposes, including paper take-profit limits. Remaining entry quantities still count;
missing intent evidence stays conservatively counted. The manager briefing marks sleeve books
from the decision journal even with zero recent decisions requested, with null marks or fee
fields when their respective evidence is unavailable. Existing response shapes are unchanged.

Sub-hour live (`1m`, `5m`, `15m`, `30m`) pauses when `user_order_feed.state` is not `connected`
and fresh; a pause whose only reason is the feed clears automatically once it is healthy (audit
`user_feed_pause_cleared`). The runtime report adds component `execution_market_data` with
`reason_code` `DEMO_MARKET_DATA` when Coinbase credentials are absent and paper books are active
(synthetic demo candles, not venue prices). Reconciliation `STATE_MISMATCH` findings carry the
deployment `mismatch_detail`; the live `Filled order has no REST fills.` pause also emits
`FILLED_WITHOUT_FILL`, and an ambiguous submit Coinbase never shows keeps `UNKNOWN_ORDERS` plus a
`STATE_MISMATCH` naming the `client_order_id`.
Hour-and-longer live still reconciles through REST. Live fill ingest pages Coinbase List Fills
until the documented `cursor` is exhausted, converts `size_in_quote` to base units, and raises
rather than returning a partial ledger when a row is unparseable, for the wrong product/order, or
missing `trade_time` / `commission` ([ADR 0059](../../../docs/decisions/0059-coinbase-list-fills-cursor-pagination.md)).
Do not treat that failure as “no remaining fills.”

The `risk` payload reports `risk_policy_registry: available` plus policy source, fingerprint, slot caps, allowlist, occupied running and open counts per mode, `daily_loss_limit_fraction`, `max_strategy_drawdown_fraction`, `max_entry_orders_per_minute`, `max_cancellations_per_minute` (counts each order once, at its first cancel time; ADR 0141), `reference_price_collar_fraction`, `allow_intra_strategy_pyramiding`, `start_safeguards` (explicit `require_convergence_warmup` / `require_market_history` / `require_live_evidence` booleans: which start warnings the policy turns into refusals, all false meaning starts and resumes only warn, [ADR 0142](../../../docs/decisions/0142-opt-in-start-safeguards.md); and `live_evidence`, the thresholds in effect where thin live-start evidence begins, [ADR 0143](../../../docs/decisions/0143-live-start-evidence.md)), optional `max_daily_loss_quote` / `max_portfolio_exposure_quote` / `max_venue_order_actions_per_minute` ([ADR 0063](../../../docs/decisions/0063-stage-5-release-discipline-ci-risk-defaults-rate-budget.md)), and pause/mismatch findings. Breaker trips prefix `mismatch_detail` with `DAILY_LOSS_LIMIT` or `STRATEGY_DRAWDOWN_LIMIT` and add a finding with that code. A live deployment still running under the compiled default (only possible from before ADR 0063) adds a `LIVE_RUNNING_ON_COMPILED_DEFAULT_POLICY` finding. The payload omits observed account balances and PnL; policy-configured fractions, integers, the pyramiding boolean, and the operator's own absolute quote caps above are allowed — they are configuration the operator set, not observed exchange balances.

Optional entry bounds `max_order_quantity`, `max_order_notional_quote`, and
`min_available_quote_reserve` are also nullable decimal strings in the primary `risk` payload.
They echo configuration, not balances; null means unset. Publication replaces the whole active
policy and omission removes that bound from the successor, without changing historical versions.
Runtime capital separately exposes qualified `risk_day_open_evidence` (`source`, `day_start`,
`equity`, `fills_fingerprint`, `marks[]`); legacy `utc_day_open_equity` remains preserved but
unverified. Current-day validity requires complete accounting, not just a same-day timestamp.

Optional fleet entry clustering fields `max_fleet_entries_per_window` (1–128) and
`fleet_entry_window_minutes` (1–1440) are nullable integers in the primary `risk` payload, set
together or both null ([ADR 0125](../../../docs/decisions/0125-correlation-aware-risk-limits.md)).
When set, the entry gate denies with reason code `FLEET_ENTRY_CLUSTER_LIMIT` once that many
distinct bot/product entries in the mode fall inside the trailing window, stopped bots included.
The denial appears as a decision `risk` row; it never pauses a book or becomes a finding.

Optional BTC-beta cap fields `max_btc_beta_exposure_fraction` (fraction in (0, 1]) and
`max_btc_beta_exposure_quote` (live-only absolute quote ceiling) are nullable decimal strings in
the primary `risk` payload (ADR 0125). When set, the entry gate denies
`BTC_BETA_EXPOSURE_EXCEEDED` (detail: `existing`, `proposed`×β, `cap`, `capital`, `fraction`,
`absolute`, reference `BTC-<quote>`) or `BTC_BETA_UNAVAILABLE` (detail: product, reference and
cause: `insufficient_history n=…<60`, `stale last_close=…`, `fetch_failed`, `invalid_history`,
or `not_loaded`). Both appear as decision `risk` rows and never pause a book.

`risk.payload.futures` echoes the optional policy futures block and
`risk.payload.futures_collateral` reports the shared-collateral gate (ADR 0129): `state`,
`cause`, `observed_at`, `initial_margin_usd`, `open_orders_hold_usd`, `position_count`,
`policy_quote`, `reserve_quote`, `peg_haircut`, `effect` (`none` \| `not_linked` \|
`live_spot_entries_denied` \| `reserve_short_entries_denied` \| `reserve_withheld`),
`reason_code` and `collateral_note`. USD and policy-quote figures stay separate.

Configuration `payload` includes `yolo_enabled` and `yolo_tiers` (Safe vs YOLO advertisement), plus `settings_file`, `yaml_loaded`, and `yaml_source_of_truth` (always true), and `effective_api_base_url` — the loopback origin agent CLIs resolve for this checkout (`THYTRADER_API_BASE_URL` / settings). Non-secret knobs including YOLO live in `thytrader.yaml` and apply without restart; leftover `THYTRADER_YOLO_TIERS=paper` is valid. Those flags never grant playbook live authority. YOLO `live` may skip `--confirm` on runtime start/pause/resume/stop; live start, live resume, and live place-order still require `--i-understand-live`
(HTTP `i_understand_live: true`). Live place-order, `set-risk-policy`, and `set-settings` still require `--confirm`. It also includes `notify_provider` and `notify_webhook_configured` (boolean only; the webhook URL is never returned).

The `monitor` payload is `thytrader-monitor-v1`: redacted memory status, deployments without cash, recent journals/notifications/why-trade records, and findings (`MEMORY_STORAGE_UNAVAILABLE`, `EXECUTION_UNAVAILABLE`, `DEPLOYMENT_PAUSED`, `DEPLOYMENT_MISMATCH`, `NOTIFICATION_FAILED`). Default-off notify (`provider=none`) is skipped, not failed. YOLO never covers journal or notify writes.

The `trade_reasons` payload is `thytrader-trade-reason-v1` rows: frozen strategy/signal/risk/notes plus ledger facts joined on read. Denied risk with no intent is absent. Notes are attributed; runtime cannot author them.

The `decisions` payload ([ADR 0087](../../../docs/decisions/0087-per-bar-decision-timeline.md)) is
`storage` (`available` / `unavailable`), the echoed `deployment_id` / `strategy_id` / `outcomes`
filters, `decisions[]`, `next_cursor`, `retention_max_rows_per_deployment` (20000), and
`retention_max_age_days` (180). Each row is a `thytrader-bar-decision-v1` record, one per
`(deployment_id, product_id, bar_starts_at)`, identical to `GET /api/v1/deployments/{id}/decisions`:

| Field | Meaning |
|---|---|
| `deployment_id`, `strategy_id`, `strategy_fingerprint`, `product_id`, `timeframe`, `mode` | Which bot, snapshot, product, clock, and `paper`/`live` book |
| `bar_starts_at`, `bar_closes_at`, `evaluated_at` | The completed bar (UTC) and when the worker journaled it |
| `outcome` | `entry_signal` (rule matched; see `action`), `no_signal`, `holding`, `exit`, `entry_blocked` (risk/freshness/sizing refused a matched rule), `skipped` (rule not evaluated), `error` |
| `reason_code`, `summary` | Stable code (`SIGNAL_MATCHED`, `CONDITIONS_NOT_MET`, `HTF_FILTER_NOT_MET`, `HOLDING`, `EXIT_STOP`/`EXIT_TRAIL`/`EXIT_TARGET`/`EXIT_TIME`/`EXIT_FLATTEN`/`EXIT_SIGNAL`, a risk code such as `PRODUCT_NOT_ALLOWLISTED`, a skip code such as `COOLDOWN`, `EVALUATION_ERROR`, `CYCLE_ERROR`) and one human line |
| `skip_reason` | `cooldown`, `max_open_positions`, `warmup`, `pending_entry`, `paused`, `stopped`, `data_gap`, `bar_settling` (only the newest decision candle is within its fixed 120-second publication wait; no entries), `user_feed_gate`, `catch_up`, `entries_disabled`, `entry_geometry`, `entry_sizing` (a matched signal whose stop/target geometry or sizing rested no order; `reason_code` is the exact cause such as `TARGET_NOT_POSITIVE`, ADR 0090), `reference_data_stale` / `reference_data_missing` (a read-only reference instrument had no usable closed bar or warmup, so no entry was attempted; `summary` names the series, ADR 0096), or `null` |
| `exit_reason` | `stop`, `trail`, `target`, `time`, `flatten`, `signal` (`exits.signal_exit`, ADR 0093), or `null` |
| `exit_rule` | Evaluated `exits.signal_exit` rule (`outcome`, `condition` tree) on post-fill bars of an open book; absent or `null` otherwise |
| `action`, `intent_id`, `order_ids`, `orders[]`, `fills[]` | `none` / `intent_created` / `order_submitted` / `order_canceled` / `repriced`, the primary intent, and orders/fills created, changed, or applied in this bar's window (a venue bracket filled between bars belongs to the next bar) |
| `rule` | `outcome` (`matched`/`not_matched`/`undefined`), `entry` tree (`node` `all`/`any`/`not` with `children`, or `comparison` with `label`, `operator`, `operator_symbol`, `left`/`right` operands carrying `label` (reference-instrument operands are prefixed with the reference's base currency and clock, e.g. `BTC · EMA(100) [1d]`, ADR 0096), `value`, `previous_value` for crossovers, and `result` `true`/`false`/`unknown`), optional `htf_filter` (`timeframe`, `outcome`, `condition`), and `signal` (the research `SignalTraceRecord`: `indicator_values[]`). `null` when the rule was not evaluated |
| `risk` | `decision` `allow`/`deny`, `reason_code`, `detail` (risk gate, freshness, or breaker), or `null` |
| `close_price`, `position` | Bar close and the end-of-bar book (`side`, `quantity`, `entry_price`, `stop_price`, `target_price` — `null` when the strategy declares `take_profit: {"kind": "none"}`) |
| `no_trade_bar` | `true` when the bar was a flat zero-volume bar for an interval without trades (ADR 0095), evaluated like any bar; `summary` then ends "(no-trade bar: no trades, flat at the prior close)". `false` otherwise and on records written before ADR 0095 |

Decimals are exact strings. A paused bar's `skip_reason` names the gate (`data_gap`,
`user_feed_gate`) when the pause came from one. Journaling never blocks trading: a failed write is
audited as `decision_journal_write_failed` and that bar is simply absent.

The `studies` payload reports `study_catalog: available|unavailable` plus newest-first catalog rows (`study_fingerprint`, `kind`, product, timeframe, window count, optional selected fingerprint / mean OOS return / stitched flag). It omits child windows and equity curves. Without PostgreSQL, `--local` is `STUDY_CATALOG_UNAVAILABLE` degraded rather than an empty healthy list. Studies do not grant paper or live authority.

The `portfolio` payload matches `GET /api/v1/portfolio`: `as_of`, `demo`, `connection_status`, `permissions`, `totals[]`, `total_value.{amount,currency}`, `total_value_basis`, `assets[]`, `unvalued_assets`. It never includes credentials or account identifiers. USD, USDC and USDT are never added together exactly: each `assets[].value` is in the asset's own cash currency (a USDC balance is valued in USDC) or in USD through its `<asset>-USD` market, and `totals[]` holds one exact total per currency (`USD` = USD cash plus USD-valued assets, `USDC`, `USDT`; rounded to cents). `total_value` (currency `USD`) is only the labelled approximation `total_value_basis: usd_pegged_approximate`: those totals added 1:1. Never use it for risk, capital or accounting. When the account cannot be read the report is `failed` with `total_value: null`, `total_value_basis: null` and empty `totals` (never a zero). An asset Coinbase has no `<asset>-USD` market for (dust such as IOTX) is listed in `unvalued_assets` and excluded from every total; the API asks Coinbase once per process, logs one INFO line, and does not log a 404 ERROR on every report (ADR 0094).

The `portfolios` payload (ADR 0088, ADR 0091) lists every portfolio (first 100): `portfolio_storage` (`available` \| `unavailable`), `portfolio_backtest_contract` (`thytrader-portfolio-backtest-v1`), `total`, and per portfolio `portfolio_id`, `name`, `mode` (`paper` \| `live`, fixed), `quote_currency`, `capital_quote`, `cash_reserve_fraction`, `allocated_fraction`, `unallocated_fraction`, `revision`, `sleeves[]` (`sleeve_id`, `strategy_id`, `strategy_name`, `product_id`, `timeframe`, `weight_fraction`, `issues` of `strategy_invalid` \| `quote_currency_mismatch` \| `product_unknown`), `largest_asset` with `largest_asset_weight_fraction` and `largest_asset_within_limit`, `limits`, `manager` (mandate and permissions the manager agent's proposals are bounded by), `deployable` (at least one sleeve and no sleeve issues), `deployment_state` (`not_deployed` \| `running` \| `partially_running` \| `paused` \| `stopped`, ADR 0091), `breaker_latched` with `breaker_reason_code` (`PORTFOLIO_DAILY_LOSS_STOP` \| `PORTFOLIO_DRAWDOWN_STOP` \| null), `pending_proposals`, `latest_backtest` (headline numbers or null), and `active_backtest_jobs`. `paper_live_fill_comparisons[]` (ADR 0097, amended by ADR 0102; at most 10, newest-linked first) compares explicitly linked paper/live strategy books bound to the same `strategy_fingerprint` (sleeves or standalone; no implicit fallback): `strategy_fingerprint`, `strategy_id`, `strategy_name`, `product_id`, and `paper` / `live` digests with `deployment_id`, `portfolio_id` (null when standalone), `status`, `entries_rested`, `entries_filled`, `entries_expired` (canceled unfilled), `entries_rejected`, `entries_working`, `average_fill_vs_limit_bps` (positive is worse than the posted limit), `average_seconds_to_fill`, and `median_seconds_to_fill` (decimal strings or null). Paper waits run to the fill bar's close; live waits end at the venue fill. Component reason codes: `OK`, `PORTFOLIO_BREAKER_LATCHED` (degraded: sleeves stay paused until `thytrader-runtime portfolio-reset-breaker`), `PORTFOLIO_SLEEVE_ISSUES` (degraded), `PORTFOLIO_STORAGE_UNAVAILABLE` (degraded). Read-only; the report cannot deploy or edit a portfolio.

The `fees` payload matches `GET /api/v1/fees`: the Coinbase maker/taker snapshot plus `suggested_*` research/paper defaults. With credentials `suggested_*` equal the account's reported rates (`suggestion_source: coinbase_account`); `current_tier` / `next_tier` (`pricing_tier`, `maker_fee_rate`, `taker_fee_rate`, `spot_volume_from` / `spot_volume_to`, `assets_from` / `assets_to`; a null upper bound is open-ended) with `qualification`, `qualification_value` and `next_tier_threshold` are Coinbase's own tier ladder for the account from `transaction_summary` (`fee_tier_without_promotion`), null when Coinbase does not report it; ThyTrader pins no schedule ([ADR 0144](../../../docs/decisions/0144-fee-tiers-from-coinbase.md)). Demo or missing credentials report `suggestion_source: unavailable` and null suggestions. Suggested rates are modeled defaults, not observed fills. The operator report alone adds `futures` (ADR 0128): the CFM futures fee tier from `transaction_summary?product_type=FUTURE` with `status` (`available` \| `unavailable`), `maker_fee_rate`, `taker_fee_rate`, `usd_volume_30d`, `fee_tier`, `as_of`, `unavailable_reason` (`unsupported` for demo, `read_failed`), and `fee_per_contract` null with `fee_per_contract_source: operator_input`: Coinbase bills futures per contract and no read-only endpoint reports that amount. Only `thytrader-operator fees --futures-preview-product-id CDE_ID` (HTTP query `futures_preview_product_id`) sends one allowlisted `orders/preview` POST for one market contract; it places no order. Then `preview_product_id`, `preview_observed_at` and `preview_commission_total` (the raw quote, **all-in**: Coinbase bills futures as notional × the tier rate plus a fixed amount per contract, and the preview is a market, taker order) are set, and `fee_per_contract` is **only the fixed per-contract part**, excluding the rate ([ADR 0133](../../../docs/decisions/0133-cfm-supervised-trade-evidence-and-fixed-contract-fee.md)): paper books and backtests charge `notional × maker/taker rate + fee_per_contract × contracts`, so entering the all-in total would count the rate twice. Supervised live fills confirmed this model: $0.11 per contract fixed plus 0.10% taker (0.095% maker) at the Intro tier, e.g. one 0.1 ETH contract at 2510 pays 0.251 + 0.11 = 0.361. `fee_per_contract_source` is `orders_preview_itemized` when the preview itemizes its commission (`fee_per_contract` = venue + clearing + regulatory commissions, shown as `preview_fixed_commission_itemized`; used only when the itemized lines add up to the total within a cent), else `orders_preview_less_taker_rate` (`fee_per_contract` = `preview_commission_total` − `preview_rate_commission`, where `preview_rate_commission` = `taker_fee_rate` × `preview_contract_size` (catalog) × `preview_price` (the preview's `est_average_filled_price`)); `preview_rate_commission` is reported whenever rate, size and price are known. The preview rounds its total to cents, so the itemized figure is the exact one. When the fixed part cannot be derived `fee_per_contract` stays null (`fee_per_contract_source: operator_input`) with `fee_per_contract_unavailable_reason` (`taker_fee_rate_unavailable`, `preview_price_unavailable`, `contract_size_unavailable`, `negative_fixed_fee`). A refused or failed preview leaves it null with `preview_unavailable_reason` (`preview_rejected`, `http_<status>`, `transport`, `malformed`, `non_usd_commission`, `unsupported` for demo, `read_failed`). It is never merged into the spot rates.

The `data_catalog` payload lists local verified Parquet datasets joined with the watchlist and worker state for `1h`, `5m`, `15m`, `30m`, `6h`, `1d`, `1m`, `2h`, and `4h`. For a watched row `complete` is watch-relative ([ADR 0095](../../../docs/decisions/0095-sparse-markets-no-trade-bars-listing-floors.md)): the verified series spans the configured lookback (equal to `watch_complete`); unwatched rows keep island completeness. `island_complete` (nullable boolean) is the dataset-level fact (contiguous published bars, `gap_count` 0). `watch_complete` is whether the series spans the configured watch lookback; a 14-day complete island with `lookback_hours: 2160` is not watch-complete, and neither is a two-minute 1m island for a 90-day watch. `watch_covered_candle_count` (nullable integer) counts the lookback window's bars the series covers, out of `watch_expected_candle_count`; `watch_coverage_ratio` (nullable number, four places) is their quotient. `synthetic_no_trade_intervals` (nullable integer) is the newest manifest's count of flat zero-volume bars published for confirmed intervals without trades. Each row also carries `watch_status` (`complete` / `backfilling` / `unknown`), a noun restatement of `watch_complete`: `worker_status=succeeded` describes the latest chunk, never the whole watch. `history_floor_at` (nullable ISO instant) is the market's listing: a backward listing search found no candle at all before it, back to 350 days past the timeframe's lookback ceiling. Coverage starts there and `watch_complete` counts the watch from that floor. Forward walks and interior no-trade gaps never set or move it. `sparsity` is island-only (`none` when the published island has zero gaps). `watch_sparsity` is `gapped` when `watch_complete` is false. Failed worker rows include redacted `failure_code` / `failure_message` matching `GET /api/v1/market-data/ingestion`. Classified missing bars over the watch window are a separate `thytrader-data inspect-gaps` report (`truncated` / `scanned_bar_count` when a server-side budget stopped the scan; [ADR 0072](../../../docs/decisions/0072-catalog-health-bounded-gaps-self-complete-ingest.md)). Dashboard ingestion (`GET /api/v1/market-data/ingestion`) reports the same watch decision. `GET /api/v1/market-data/datasets` lists island fingerprints only. The catalog's dataset side is catalog-grade: each newest revision passes structural checks (manifest facts, content address, file presence, intact Parquet files) from a stat-identity cache, and exact fingerprints are re-verified when a run binds a dataset ([ADR 0085](../../../docs/decisions/0085-fast-research-ingest.md)). `failure_code: provider_rate_limited` means Coinbase throttled the worker and it is backing off. Strategy, paper, live, and discretionary clocks are that same venue set ([ADR 0040](../../../docs/decisions/0040-venue-strategy-paper-live-htf-clocks.md)). Extra catalog timeframes may also back an `htf_filter` dataset when they are a strictly coarser integer multiple of LTF (ADR 0025, ADR 0040, ADR 0041), or an optional per-indicator `timeframe` (ADR 0042). Paper and live evaluate those strategies on last-completed complete-only extra-TF and HTF bars.

Health `components[]` may include `portfolio_history` (worker snapshot freshness). That component is not account balances and not deployment inventory; use `thytrader-operator portfolio` (balances) and runtime `show` respectively ([playbook skill](../../thytrader-playbook/SKILL.md#portfolio--research-manual-sequence)).

Health `payload.research_workers` (ADR 0092; `null` without PostgreSQL) reports the research worker pool, the only place backtests, studies, and portfolio backtests run: `configured_workers` (pool size the workers report, `null` until one has), `live_workers` (heartbeated within ~30 s), `queue` (`queued`, `running`, `oldest_queued_at`, `oldest_queued_age_seconds` across both queues), the same four fields split into `research_jobs` (backtests and studies) and `portfolio_backtests`, and `workers[]` per slot: `slot`, `pid`, `state` (`starting` \| `idle` \| `running` \| `stopping`), `live`, `job_id`, `job_kind` (`backtest` \| `study` \| `portfolio_backtest`), `jobs_completed` (since the process started; workers recycle), `rss_bytes`, `started_at`, `heartbeat_at`, `heartbeat_age_seconds`. A `queued` job is waiting for a free worker. The `research_worker` component reason codes: `READY`, `RESEARCH_WORKER_PARTIAL` (some slots silent, degraded), `RESEARCH_WORKER_STALE` (no live worker, degraded), `RESEARCH_WORKER_MISSING` (no worker ever reported, degraded), `RESEARCH_QUEUE_UNAVAILABLE` (queue unreadable, degraded), and `HEARTBEAT_UNAVAILABLE` without PostgreSQL.

Health `payload.ops_contract` names the CLI/API content identity (`id`, `backtest_engine`, paper/live timeframes, `htf_filter_runtimes`, `indicator_timeframe_runtimes`, `indicator_offset_runtimes`, `indicator_operand_offset_runtimes`, `signal_exit_runtimes`, `indicator_kinds`, `position_sides`, `attached_entry_brackets`, `paper_deploy_fee_fields`, `experiential_model_engines`, `risk_breakers`, `order_rate_limits`, `reference_price_collars`, `trade_reason_journals`, `decision_journals`, `multi_instrument_documents`, `intra_strategy_pyramiding`, `lifecycle_commands`, `strategy_model`, `portfolio_model`, `portfolio_modes`, `portfolio_backtest_contract`, `async_backtest_job_statuses`, `research_job_expiry_hours`, `research_worker_pool`, `spot_quote_currencies`, `catalog_health`, `take_profit_kinds`, `live_protection_kinds`, `backtest_diagnostics`, `fee_suggestion_source`, interval cap, expected Alembic revision; the authoritative field list is `$defs.OpsContractPayload` in [operator-report-v1.schema.json](operator-report-v1.schema.json)). `/health/live` and `/health/ready` also return `ops_contract_id`. A missing or unequal contract, or an application version mismatch, means a stale Compose image — rebuild with `make run`. Do not treat HTTP 200 + `0.1.0` as proof the running image matches this checkout.

The `products` payload lists enabled USD, USDC, and USDT spot products from the venue
catalog. Each row carries `product_id`, `base_currency`, `quote_currency`, `trading_enabled`,
`status` (venue status text such as `online`, or `null` when not reported), `alias` (the
product whose order book this one shares, such as `BTC-USD` for `BTC-USDC`, or `null`), and the
order constraints `price_increment`, `base_increment`, `quote_increment`, `base_min_size`, and
`quote_min_size` as exact decimal strings: an order's base size is a multiple of
`base_increment` and at least `base_min_size`, a limit price is a multiple of
`price_increment`, and a quote notional is at least `quote_min_size`. With `?kind=future` or
`?kind=all` (CLI `--kind`) the payload adds `kind`, `futures[]`, `futures_catalog_fingerprint`
and `futures_catalog_observed_at`; without it those keys are absent and the spot payload is
unchanged. `kind=future` leaves `products` empty. Each futures row ([ADR 0126](../../../docs/decisions/0126-futures-instrument-catalog-read-only.md))
carries `product_id`, `kind` (`perpetual_future` \| `dated_future`), `contract_code`,
`underlying` (venue `contract_root_unit`), `settlement_currency` (`USD`), `contract_size`,
`price_increment`, `base_increment` and `base_min_size` (contracts), `expires_at` (`null` for a
perp), `venue_expiry_at` (a perp's is the `2089-12-30` sentinel), `listed_expiry`,
`twenty_four_by_seven`, `trading_enabled`, intraday/overnight long/short margin rates,
`funding_interval_seconds`, `funding_rate`, `funding_time`, `session_open`, `session_state`,
maintenance window, `asset_type`, `display_name` and `orderable: false`. `null` is unknown,
never zero. Component `futures_products` reason codes: `OK`, `FUTURES_CATALOG_UNCONFIGURED`
(degraded, demo mode), `FUTURES_CATALOG_UNAVAILABLE` (failed). The `indicators` payload lists the 53 implemented kinds only ([ADR 0086](../../../docs/decisions/0086-indicator-catalog-expansion-and-offset.md)), in this order: ema, sma, rsi, atr, volume_sma, highest, lowest, stdev, stdev_sample, roc, williams_r, cci, wma, momentum, mfi, macd, bollinger, stochastic, adx, identity, constant, dema, tema, hma, kama, vwma, supertrend, parabolic_sar, aroon, ichimoku, vortex, linear_regression, trix, stochastic_rsi, ppo, ultimate_oscillator, awesome_oscillator, cmo, tsi, keltner, donchian, bollinger_percent_b, bollinger_bandwidth, natr, choppiness, historical_volatility, obv, cmf, accumulation_distribution, vwap, force_index, zscore, percent_rank. Each row carries `kind`, `label`, `category` (`trend`, `momentum`, `volatility`, `volume`, `statistical`, or `price`), a one-line `summary`, `inputs`, `input_mode` (`configurable`: author picks one of open/high/low/close/volume; `locked`: exactly `inputs` in that order; `none`: omit input), `default_input`, `parameter_kind`, `period_min`/`period_max` (bounds of the required integer parameters), `parameters` (each `name`, `label`, `value_type` `integer`/`decimal`, `minimum`, `maximum`, `exclusive_minimum`, builder `default`, `optional`, and one-line `help`; decimals are strings), `constraints` (ordering rules such as `fast_period < slow_period`), `outputs` (series names for multi-series kinds; empty for single-output), `warmup` (formula in parameter names), `default_warmup_bars`, `convergence` (`recursive` when a seeded stage keeps settling after the first value, else `exact`), `default_convergence_warmup_bars` (bars until the seed weighs at most 1e-3 at default parameters; ADR 0140), `anchor_sensitive` (state that depends on the series start for any warmup), `supports_timeframe`, and `supports_offset` (false only for `constant`). `parameter_kind` is one of `period`, `none`, `value`, `macd` (MACD and PPO), `bollinger` (Bollinger, %B, bandwidth), `stochastic`, `kama`, `supertrend`, `parabolic_sar`, `ichimoku`, `stochastic_rsi`, `ultimate_oscillator`, `awesome_oscillator`, `tsi`, `keltner`, `historical_volatility`, or `signal` (OBV and A/D). Unlisted kinds are not present. Optional per-indicator `timeframe` and bar-lag `offset` are strategy-document fields, not catalog rows; health `ops_contract.indicator_timeframe_runtimes` and `ops_contract.indicator_offset_runtimes` name research, paper, and live.

The support-bundle `payload` nests the other reports unchanged (it does not nest `runtime`, `data_catalog`, `products`, `indicators`, or `studies`).

Occupied product runtimes (`open` / `pending_exit`) missing their own position add protection
reason `runtime_position_unresolved`, nullable quantitative cover and unresolved accounting even
when sibling inventory survives. Read success does not certify product flatness or incident recovery.

Portfolio deployment/briefing report models additionally qualify current accounting: sleeve,
`breaker`, `exposure` and briefing `performance` carry `accounting_complete`; breaker/exposure
carry `unresolved_deployment_ids`. Sleeve `net_pnl` / `exposure_quote` and missing-read
`open_books`, breaker `equity`, exposure `total_quote` / `fraction_of_capital`, affected asset
`exposure_quote` / `fraction_of_capital`, and briefing `equity` / `net_pnl` / `return_fraction`
are nullable. Existing nullable current equity/return/drawdown/daily-PnL fields also become unknown
when dependent economics are unresolved. Recorded baselines, allocations, caps, historical
backtests/journal and independent projected-row/asset evidence remain available. Run history and
residual exposure have different scopes; no report changes policy, controls or order authority.

The committed JSON Schema is [operator-report-v1.schema.json](operator-report-v1.schema.json). Run `uv run thytrader-operator schema-check` to verify skill docs against `SCHEMA_VERSION`.

Decision schema shape is unchanged by ADR 0106. Protective maintenance with inventory is
`outcome: holding`, not a canceled `pending_entry`; linked order purposes/statuses explain the
replacement. Existing historical decisions are not rewritten. Exposure verdict `detail` includes
exact Decimal existing exposure, proposed notional, effective cap, and account capital; allocation
denials identify the reservation. `BREAKER_MARK_MISSING` retains its code but identifies the
deployment and whether inventory marks or equity/day-open baselines are missing. These are risk
calculation diagnostics, not a list of account balances. The operator `risk` payload remains
unchanged and continues omitting balances.

Indicator operands may independently add `offset` (0–500; ADR 0099), including multi-series reads. Health `ops_contract.indicator_operand_offset_runtimes` names research, paper, and live. Lagged signal values use `id@N` / `id.series@N`; original output keys stay present. Rule labels show declaration plus operand lag on the indicator's native clock; missing lagged history remains unknown.

`portfolio_sleeve_operations: ["batch_add", "create_with_sleeves"]`:
optional initial sleeves on portfolio creation are validated and persisted atomically at revision 1
([ADR 0101](../../../docs/decisions/0101-atomic-portfolio-creation-with-sleeves.md)). This is a
definition mutation in the confirmed portfolio lane and grants no runtime authority.

`runtime_observability: fee_adjusted_book_pnl`: deployment detail
(`thytrader-runtime show`) position rows, including compatibility `position`, and portfolio
deployment (`thytrader-portfolio deployment`) sleeve `books[]` add nullable decimal strings:
`entry_fees` for paid fees allocated to held inventory and `unrealized_pnl_net` for gross
`unrealized_pnl` minus those fees. Future exit fees are excluded. Null means no mark or
unverified fill evidence (missing/mismatched or above the 1000 applied-fill window cap), not zero.
Partial exits allocate fees proportionally; adds accumulate them. Operator aggregate ledger
fields keep their existing semantics. See [ADR 0100](../../../docs/decisions/0100-fee-adjusted-open-book-pnl.md).


`runtime_observability: explicit_deployment_twins`: each comparison row represents a saved pair. Multiple
rows may have the same fingerprint: identify a pair by its paper and live deployment ids.
`GET /api/v1/deployments/{id}/twin` returns `{deployment_id, twin}`; `twin` is null or an object
with UUID `paper_deployment_id`, UUID `live_deployment_id`, and UTC timestamp `linked_at`.
Link/unlink are confirmed runtime metadata controls; they confer no trading authority.

`async_study_planning: "worker"`, `newest_bar_settle_seconds: 120`, and `strategy_library`
`origin_counts`: Strategy-library HTTP pages add `origin_counts` with
nonnegative `operator`, `research`, `all` counts after the tag filter and before origin filtering
or pagination. Async 202 echoes stay unchanged; planning failure appears on the durable job.

For rule-equivalent clone twins (ADR 0105), each `paper` / `live` fill digest adds its actual
`strategy_fingerprint` (nullable when unavailable). The compatibility top-level fingerprint is
the paper side's identity; it does not claim the two identities match. The server verifies pinned
rules before storing an explicit link (`runtime_observability: rule_matched_deployment_twins`);
report selection remains persisted-link-only.

## Account-read and audit evidence

`runtime_observability` advertises `exchange_read_failures` and `audit_failure_evidence`.
Exchange `payload.failure` is null or an object with
`operation` (`balances`, `permissions`, `price`, `fees`, `open_orders`,
`futures_open_orders`, `futures_fees`), `kind` (`http`, `timeout`,
`network`, `invalid_response`), and nullable integer `http_status`. Health component
details carry the same safe summary. Neither response text nor exception messages appear.

Reconciliation and runtime reconciliation findings add nullable `audit_event`. For
`AUDIT_FAILURES`, it contains `event_id`, `occurred_at`, `action`, nullable provider/product,
`recovery_status` (`recovered`, `unresolved`, `unknown`), nullable `recovery_event_id`,
and nullable `recovered_at`. Findings inspect the newest 20 audit events. Only known
WebSocket pairs strictly later on the same feed match. `unresolved` means no match
in this window; `unknown` means no recovery rule. Recovered failures remain degraded
findings. Audit event raw details are excluded, including balances and account IDs.

Account-GET retry rules (`attempts` 1 or 2): see `SKILL.md`.

## Research reliability and cost attribution (ADR 0109)

Catalog observation fields and decision `protection_update` tracing: see `SKILL.md`.

Backtest `payload.cost_attribution` follows `thytrader-cost-attribution-v1` with its
own `attribution_fingerprint`, source `result_fingerprint` / `run_fingerprint`,
`trade_count`, and exact decimal-string `fill_price_pnl_before_fees`, `entry_fees`,
`exit_fees`, `net_pnl`, `accounting_residual`, and `summary_net_pnl_delta`. Modeled
spread/slippage are already in fill prices. The residual is ledger net minus
(before-fees PnL minus both fees); the delta is summary net minus ledger net.
This report does not change canonical result bytes and is null for paper/live.

## Readiness preflight and venue reconciliation (ADR 0114)

In `readiness.payload.paper`, `books` and `committed_starting_cash` exclude verified
flat stopped books. Running, paused, exposed, working and uncertain books remain in
scope. Other quotes are excluded from the sum and flagged. A verified retired book
in another quote needs no conversion and causes no warning (ADR 0157).

Futures (ADR 0127): `readiness.payload.futures` is `null` when no CFM mirror snapshot exists.
An absent or empty mirror adds `FUTURES_ACCOUNT_UNKNOWN` (severity `unknown`) when managed
live books or unknown stopped scope require observation; persisted duty findings remain.
No books or completely retired historical books do not require a missing-observation finding.
Storage failures, failed observations and stale receipts retain their existing unknown findings.
A null section never supplies synthetic balances, margin, positions or an observation time.
With a receipt: `observed_at`, `stale`, `enablement`, `currency: USD`, `futures_buying_power`,
`cbi_usd_balance`, `cfm_usd_balance`, `available_margin`, `liquidation_threshold`,
`liquidation_buffer_amount`, `liquidation_buffer_percentage`, `margin_ratio`, `unrealized_pnl`,
`funding_pnl`, `positions` (`product_id`, `side`, `number_of_contracts`; `null` when unknown) and
`collateral_note`. `venue_reconciliation.payload.futures`: `positions_source`
(`mirror_snapshot` \| `stale` \| `unavailable` \| `not_observed`), `positions_observed_at`,
`positions[]` (`product_id`, `side`, `number_of_contracts`, `contract_size`, `underlying`,
`current_price`, `notional_usd`, `classification: external_unmanaged`),
`unmanaged_notional_usd` (only when every notional is known), `orders[]` (same shape as foreign
spot orders), `orders_listing` (scope `futures_order_history_nonterminal`) and `note`. An
account adapter without a futures listing reports the orders as not observed (`failure.kind:
unsupported`) without a finding. The futures-account report adds `margin_ratio` and
`collateral_note`.

`readiness` (`GET /api/v1/operator/readiness`, optional `deployment_id` or `portfolio_id`;
neither is the fleet) is advisory. `payload.account.enforcement` is `advisory_only`.
`capital_base` is venue available quote in the policy quote currency plus managed long
inventory cost and working buy-entry reservations. Caps are `null` when that balance is
unknown. `ALLOCATION_OVERCOMMITMENT` is advisory (sizing limits, not reserved funds) and sums
only running and paused live books; stopped books never size another entry.
`ACCOUNT_EXPOSURE_CAP_EXCEEDED`, `PRODUCT_EXPOSURE_CAP_EXCEEDED`,
`PORTFOLIO_EXPOSURE_CAP_EXCEEDED`, and `PORTFOLIO_ASSET_EXPOSURE_CAP_EXCEEDED` are
violations of recorded position cost plus working entry remainders, not live marks. `PAPER_FEE_ASSUMPTION_MORE_OPTIMISTIC` means a
running or paused paper book assumes cheaper maker/taker rates than account evidence (for example
older `0.001`/`0.002` versus account `0.005`/`0.009`); stopped books are not compared. `FEE_EVIDENCE_UNAVAILABLE` means no
comparison was invented. Quote currencies are never summed; `QUOTE_CURRENCY_MISMATCH`
excludes other quotes using actual product books (including mixed-product snapshots),
not only the primary deployment product. Mixed deployments have `quote_exposures[]`
and null cross-quote totals. `account.inventory` and each portfolio's `inventory`
state read `status` separately from `accounting_status` (`complete` / `unresolved` /
`unavailable`) and `unresolved_deployment_ids`. Incomplete managed reads or retained unresolved
economics null total exposure, effective account caps, and remaining capacity.
`BOOK_ACCOUNTING_UNRESOLVED` identifies affected books. Per-quote deployment `inventory_cost`
and `exposure` can be null while independent working reservations and stored allocations remain
known. A prior valid day opening/profit does not repair inventory projection. Scoped deployment rows still use every live book for
account capacity and every relevant sibling for portfolio exposure.
`portfolios[].runtime_available=false` means `breaker_latched=null`, never false.
Missing/truncated portfolio scope sets `payload.portfolio_scope_complete=false` and
degrades health. `tighter_daily_breaker` compares only live, policy-quote portfolios;
paper/other-quote stops are `not_comparable`. The report never changes policy.

`venue_reconciliation` (`GET /api/v1/operator/venue-reconciliation`) compares managed live
books with a fresh venue listing. `EXTERNAL_INVENTORY` and `EXTERNAL_OPEN_ORDERS` are
information, not errors, and are never flattened or cancelled. `MANAGED_INVENTORY_SHORTFALL`
and `MANAGED_ORDER_NOT_AT_VENUE` are warnings; unknown is not rejected. `balances_listing`
and `orders_listing` are `complete` or `unavailable`; `managed_listing` separately
states `complete`, `partial`, or `unavailable`, with read/expected counts and missing
book IDs. Separate `accounting_status` (`complete` / `unresolved` / `unavailable`) and
`unresolved_deployment_ids` disclose retained unresolved inventory/executions even when read
`status=complete`. `MANAGED_ACCOUNTING_UNRESOLVED` makes affected asset quantities and foreign
differences null (`managed_unknown`); unaffected assets and order ownership checks remain
independent. Either incomplete read side leaves dependent `foreign_quantity`, `foreign`,
`orphan`, and `matched` null, never guessed; incomplete managed asset rows are
`managed_unknown`. Missing storage cannot establish an empty managed fleet.
`orders_listing.scope=spot_order_history_nonterminal` means all spot-history pages
(no status/time/source/account filter), retaining OPEN/PENDING/QUEUED/CANCEL_QUEUED/
EDIT_QUEUED. Queued cancellations remain working. Unknown statuses, malformed rows/
pages, duplicate order IDs, cursor cycles, and page exhaustion fail closed. Managed
pending submissions match by client ID; a locally terminal managed order still working
at the venue is `MANAGED_ORDER_STATUS_MISMATCH`, not external activity. Duplicate
balance rows are summed; malformed balance evidence fails the listing. These are
sequential REST reads, not an atomic snapshot. No account identifiers or secrets.

## Futures account mirror (ADR 0127)

`futures_account` is read-only (`balances_omitted=false`; no identifiers). `payload`:
`observed_at`, `age_seconds`, `stale` (older than 180 s), `enablement` (`enabled` \|
`not_enabled` \| `unknown`; `null` before the first snapshot), `read_failures` (`operation:reason`
tokens), `balance` (`currency: USD` plus every balance-summary amount and the
`intraday_margin` / `overnight_margin` measures as exact decimal strings or `null`),
`positions` (`null` when unread, `[]` when none; each `product_id`, `side` `long` \| `short` \|
`unknown`, `number_of_contracts` in contracts, USD prices and PnL, `expiration_time`),
`intraday_margin_setting`, `margin_window_type`, `margin_window_end_at`,
`intraday_killswitch_enabled`, `enrollment_killswitch_enabled`, `margin_ratio`,
`spot_collateral` and `orderable: false`. `spot_collateral` is the same cycle's spot
`usdc_available`, `usdc_hold`, `usd_available`, `usd_hold` (exact strings, each in its own
currency) or `null` when that read failed (`spot_balances:<reason>` in `read_failures`) or the
snapshot predates schema revision `0074`. Amounts are USD and are never added to USDC or USDT
amounts. Component reason codes: `OK`, `STORE_DISABLED`, `STORE_UNAVAILABLE`,
`FUTURES_MIRROR_NOT_RUN`, `FUTURES_MIRROR_STALE`, `FUTURES_ACCOUNT_UNKNOWN`,
`FUTURES_READ_FAILURES` (any failed CFM or spot read).

## Futures account history (ADR 0127 §10)

`futures_account_history` is read-only (`balances_omitted=false`; no identifiers). `payload`:
`since`, `until` (exclusive), `mirror_interval_seconds` (60), `max_rows` (2880), `row_count`,
`truncated` (more rows matched; the oldest `max_rows` are returned), `rows[]`, `gaps[]`,
`margin_window_changes[]`, `read_failure_rows`, `spot_unknown_rows`, `collateral_note` and
`orderable: false`. Each row: `observed_at`, `enablement`, `read_failures`, `balance` (the
`futures_account` balance object), `positions` (`null` unread, `[]` flat), `intraday_margin_setting`,
`margin_window_type`, `margin_window_end_at`, `margin_ratio`, `spot_collateral`. Each gap:
`start`, `end`, `seconds` (more than 180 s without a snapshot, the window's start and end
included; no trailing gap on a truncated page). Each window change: `observed_at`,
`previous_window_type`, `window_type`. Component reason codes: `OK`, `STORE_DISABLED`,
`STORE_UNAVAILABLE`, `FUTURES_HISTORY_EMPTY`, `FUTURES_HISTORY_TRUNCATED`,
`FUTURES_HISTORY_GAPS`, `FUTURES_READ_FAILURES`, `FUTURES_SPOT_BALANCES_UNKNOWN`.

## Paper futures books (ADR 0129)

`futures_books` is read-only (`balances_omitted=false`). `payload`: `paper_capital_usd`
(`null` while the policy's futures block or envelope is unset), `committed_paper_cash_usd`,
`futures_policy_set` (`true` \| `false` \| `null` when the policy is unreadable), `books[]`,
`collateral_note` and `live_supported: true` (since ops contract v106). Each book (the same object as
`GET /api/v1/deployments/{id}/futures`, which is 404 for a spot bot): `deployment_id`,
`strategy_name`, `status`, `mode`, `product_id`, `currency: USD`, `contract_kind`
(`perpetual_future` \| `dated_future` \| `null`), `underlying`, `contract_size`,
`fee_per_contract`, `maker_fee_rate`, `taker_fee_rate`, `catalog_fingerprint`, `bound_at`, `side`
(`long` \| `short` \| `flat`), `contracts`, `base_quantity`, `entry_price`, `mark_price`,
`marked_at`, `paper_starting_cash`, `cash`, `equity`, `notional`, `leverage`,
`policy_max_leverage`, `overnight_long_margin_rate`, `overnight_short_margin_rate`,
`margin_observed_at`, `initial_margin`, `maintenance_margin`, `liquidation_buffer_fraction`,
`min_liquidation_buffer_fraction`, `liquidation_price`, `funding_total`, `funding_hours`,
`funding_overdue_since`, `recent_funding[]` (`funding_time`, `signed_quantity`, `mark_price`,
`rate`, `amount`; newest first, at most 24), `daily_loss_latched`, `entry_blocks` (subset of
`FUTURES_CONTRACT_UNBOUND`, `FUTURES_MARGIN_UNKNOWN`, `FUNDING_HISTORY_MISSING`,
`FUTURES_POLICY_UNSET`) and `unknown` (subset of `binding`, `mark`, `margin_rates`, `funding`,
`policy`). Amounts are exact USD decimal strings; `null` is unknown, never zero; USD is never
added to USDC or USDT. Ratios have six decimal places; `liquidation_price` is rounded one cent
towards the mark. Component reason codes: `OK`, `NO_FUTURES_BOOKS`, `FUTURES_EVIDENCE_UNKNOWN`,
`STORE_UNAVAILABLE`.

## Futures funding history (ADR 0126)

`funding` is read-only. `payload` holds `window_starts_at` / `window_ends_at` (the window ends
at the start of the next UTC hour), `hours`, `product_id` (or `null`), `poller` (`null` before
the first poll), `contracts[]` and, only for one `product_id`, `rows[]`. Rates are exact decimal
strings per `interval_seconds` (3600 on CFM). `latest_settled: false` marks the hour the listing
still names. Gaps are judged only for hours before the last successful poll's hour and after
`history_starts_at`; gaps of a contract with `twenty_four_by_seven: false` (trading sessions)
are listed but do not degrade the report. Component reason codes: `OK`, `STORE_DISABLED`, `STORE_UNAVAILABLE`,
`FUTURES_POLLER_NOT_RUN`, `FUTURES_POLLER_STALE`, `FUNDING_HISTORY_GAPS`,
`FUNDING_RATE_CONFLICT`. No account data is read.

## Fleet entry health (ADR 0130)

`fleet_health` (`GET /api/v1/operator/fleet-health`) payload:

- `entries` (also `readiness.payload.fleet_entries` and `risk.payload.fleet_entries`, `null`
  only on reports built without it): `evaluated_at`, `complete` (false when deployments could
  not be listed; `scopes` is then empty and `detail` says why), `live_entries_admissible`
  and `paper_entries_admissible` (worst scope of the mode; `yes` when none is occupied), and
  `scopes[]` with `mode`, `scope`, `entries_admissible` (`yes`/`blocked`/`unknown`),
  `reason_codes`, `blocking_deployment_ids`, `running_deployments`, `occupied_deployments`,
  `alert_subject`, and `checks[]` (`check`, `status` `pass`/`blocked`/`unknown`/
  `not_applicable`, `reason_code`, `blocker_class` `evidence`/`latch`/`policy`/`capacity`/
  `transient`/`operator`, `fleet_wide`, `detail`, `deployments[]` with `deployment_id`,
  `status`, `product_id`, `detail`; at most 20 books per check).
- `decisions`: `storage`, `window_hours` (24), `since`, `running_deployments`, `rows_read`,
  `truncated`, `unreadable_deployment_ids`, `reasons[]` (`outcome`, `reason_code`,
  `skip_reason`, `rows`, `deployments`, up to 20 `deployment_ids`, `latest_bar_closes_at`)
  and `systemic[]` (`kind` `evidence_block`/`shared_reason`/`sizing_skips`/`warmup_stuck`,
  `outcome`, `reason_code`, `rows`, `deployments`, `deployment_ids`, `detail`).
- `alert_storage` and `open_fleet_alerts[]` (`subject`, `severity`, `detail`,
  `first_seen_at`, `last_seen_at`, `occurrences`).

Components: `fleet_entries` (`OK`; `FLEET_ENTRIES_BLOCKED` failed for a live evidence block,
degraded otherwise; `FLEET_ENTRY_CAPACITY_FULL` when only capacity, clustering or a disarm
block; `FLEET_ENTRIES_UNKNOWN`) and `fleet_decisions` (`OK`, `SYSTEMIC_ENTRY_BLOCKERS`,
`DECISION_STORAGE_UNAVAILABLE`, `DECISION_JOURNAL_READ_FAILED`). `readiness` and `risk` add the
same `fleet_entries` component. `health`'s `fleet_entries` component reads the open alerts
instead (`OK`, `FLEET_ENTRIES_BLOCKED`, `FLEET_ENTRY_ALERTS_UNAVAILABLE`).

## Execution cycle timing (ADR 0131)

`health.payload.execution_cycle` (`null` when the process has no cycle store or none is
recorded): `interval_seconds`, `budget_seconds` (interval plus 30 s, ADR 0132),
`last_duration_seconds`, `last_completed_at`, `slowest_phase`, `in_progress_seconds` (set while
the newest recorded cycle has not completed) and `slow` (duration, or the running cycle's age,
above `budget_seconds`).

`runtime.payload.execution_cycle`: `summary` (as above), `in_progress_started_at`, `latest`,
`recent[]` (`started_at`, `duration_seconds`, `venue_requests`; up to 20, newest first, `null`
durations for unfinished cycles), `recent_median_seconds`, `recent_max_seconds` and
`recent_slow_cycles`. `latest` is one cycle report: `cycle_id`, `started_at`, `completed_at`,
`duration_seconds`, `interval_seconds`, `deployments_listed`, `books` (`running`, `paused`,
`stopped` visited), `book_failures`, `slowest_phase`, `phases[]` (`name` `setup` \|
`portfolio_supervision` \| `books` \| `risk_snapshots` \| `safety_supervision` \|
`fleet_supervision`, `seconds`, `venue_requests`, `venue_seconds`, `db_statements`,
`db_seconds`), `slowest_books[]` (up to 10: `deployment_id`, `product_id`, `timeframe`, `status`,
`mode`, `kind`, `seconds`, `venue_requests`, `venue_seconds`, `db_statements`, `db_seconds`,
`window_range_requests`, `warming`, `failed`), `venue`
(`requests`, `errors`, `seconds`, `max_seconds`, `endpoints[]` with `method`, `endpoint` (path
shape, ids as `{id}`), `requests`, `errors`, `seconds`, `max_seconds`; up to 15, costliest
first), `database` (`statements`, `seconds`: every SQL statement of the cycle, no SQL text)
, `window_cache` (`windows`, `cached_candles`, `range_requests`, `warming_events`,
`warming_books`), `book_groups[]` (`status`, `mode`, `books`, `seconds`, `venue_requests`,
`venue_seconds`, `db_statements`, `db_seconds`) and `shared_reads` (reads served from an
identical earlier read in the same cycle; ADR 0132). Venue figures count every Coinbase REST call the cycle made (market data,
broker and balance reads); demo mode records none.

Component `execution_cycle` (on `health` and `runtime`): `CYCLE_WITHIN_BUDGET`,
`CYCLE_IN_PROGRESS`, `CYCLE_SLOW` (degraded), `CYCLE_TIMING_MISSING` (degraded),
`CYCLE_TIMING_UNAVAILABLE` (degraded).

## Safety alerts (ADR 0115)

`alerts` is read-only. `payload.storage` is `available` or `unavailable`. Row `scope` is
`deployment`, `worker`, `fleet` (`FLEET_ENTRIES_BLOCKED`, subject `fleet:<mode>:<scope>`;
ADR 0130) or `desk` (`DESK_WAKES_FAILING` / `DESK_WAKES_STALLED` / `DESK_UNREADABLE`, subject
`desk:<desk_id>`: an active agent desk whose newest 3 wakes failed, that has not woken for 3
cadences plus 10 minutes, or whose stored row fails validation and is left out of the desk list;
critical for a live desk, warning for paper; ADR 0147, `thytrader-desk` skill).
`payload.open_alerts`
and `payload.resolved_alerts` are durable rows (`code`, `severity`, `subject`, `detail`,
`occurrences`, `delivery.status`). `delivery_warning` is set when `notify_provider=none`:
the local feed still works and no webhook destination is invented. Open critical alerts
make `overall_status` `failed`. Counts/status use the full open inventory; the bounded display
prioritizes critical rows and reports truncation in `partial_result_warnings`.
This report never places, cancels, or escalates orders.
A `STOP_TRIGGERED_UNFILLED` row means a protective stop traded through and remained
unfilled; supervision does not submit a market order. When every resting closing-side stop
of an occupied live book is triggered-unfilled, the book also reports `STOP_UNCOVERED`:
the resting orders no longer evidence cover. Unresolved fill economics make a live book's cover
`STOP_COVERAGE_UNKNOWN`, but a live position with no working stop at all (confirmed, pending,
or unknown) still reports critical `STOP_UNCOVERED`. Unknown evidence never resolves an alert;
only that check's verified absence (or authoritative deployment removal) does. Partial
snapshots/inventories and cold/warming caches are not recovery. Applied-but-unprojected owned
fills and unsettled canceled/filled executions likewise cannot clear protection/trigger incidents
on missing positions or terminal status; independent authoritative checks may still recover. Implausibly future lease
expiries indicate unknown age/possible clock skew, not verified freshness. Worker error counts persist across
restart; observing a held supervision pause does not fabricate additional errors. A
`WORKER_BOOK_FAILURES` alert and the `WORKER_CONSECUTIVE_FAILURES` pause note record the last
exception type (`last error: <Type>`) when available, never its message. A detail beginning
`WORKER_CONSECUTIVE_FAILURES: entries paused after` means the worker observed the saved
pause. After manual paper resume this alert can remain open with an unchanged count
until the next verified decision. Check the current deployment status separately.

Delivery timestamps never refresh safety evidence. Notification attempts use durable claims
and a stable ID per page, one per alert and severity (`uuid5(alert id, "severity:<severity>")`;
the body names the alert as `alert=<id>`); recipients must dedupe those IDs to prevent duplicate
handling across ambiguous send/ack crashes. Each severity's page has its own attempt budget;
`delivery.attempts` is the row's total across severities. Bounded retries can exhaust without external delivery. `notify_provider=none` records `skipped` with zero attempts spent,
while the durable alert stays locally readable.

`components[]` holds `alerts` and `alert_delivery`; operator `health` carries the same
`alert_delivery` component (ADR 0138). Its `reason_code` is one of `DELIVERY_CONFIGURED`
(healthy webhook), `DELIVERY_FAILED` (degraded: an open alert's delivery failed),
`DELIVERY_DISABLED_WHILE_LIVE` (degraded: `none`/`log` while a LIVE book holds risk, meaning
RUNNING, PAUSED, or STOPPED with residual exposure; the detail counts them), `DELIVERY_DISABLED_LIVE_UNKNOWN` (degraded: fleet unreadable) or
`DELIVERY_DISABLED` (healthy: no live book at risk). Ops contract v98 advertises this as
`runtime_observability: live_alert_delivery_health`. Webhook URLs and secrets are never reported.
Ops contract v99 adds `alert_min_severity`: the `configuration` report carries
`notify_min_severity` (`info`, `warning` or `critical`), and alert rows below it show
`delivery.status` `skipped` with detail `below notify_min_severity=<value>: alert retained locally`
and zero attempts spent; a `failed` row stays `failed` (ADR 0139). The `configuration` report
payload carries `yaml_invalid`; when true its component is `degraded`
(`YAML_INVALID_PREVIOUS_IN_FORCE`): the file on disk does not load and the last valid settings
remain in force.

## Paper fees and backtest comparisons

`readiness` checks active paper spot books against spot rates and paper futures books
against futures rates. A missing required schedule yields `FEE_EVIDENCE_UNAVAILABLE`
and identifies the affected market. A successful read for the other market still permits
that comparison. `PAPER_FEE_ASSUMPTION_MORE_OPTIMISTIC` identifies a lower modeled rate.
Check maker and taker gaps separately. The summary shows spot when both are required.
The percentage comparison alone cannot verify fixed contract charges.

For `performance --result-fingerprint`, `metrics.exposure_fraction` is position-bars
per evaluation bar. Overlap can take it above one. When present,
`metrics.time_in_market_fraction` is the share of bars holding any position. Freshly
computed metrics omit that field when both values coincide. For multi-product runs
`metrics.buy_and_hold_product_id` labels the gross comparison, using the alphabetically
first covered market at both flat endpoints. A missing gross return means comparison
data was unavailable. For older summaries, verify full metrics before naming the market.

Sharpe, Sortino, annualized volatility, CAGR and Calmar are unavailable if equity reaches
zero or becomes negative at any point in the simulation.
