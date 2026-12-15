# Operate ThyTrader

You can run ThyTrader from the browser, from the confirmation-gated `thytrader-*` CLIs, or both.
An authorized agent can drive the same loop end to end through the shipped skills, but nothing
requires one.

This guide follows the browser. Each section names the matching CLI where there is one. The full
command reference is [`skills/README.md`](../../skills/README.md). If an agent is operating a
running instance, open it in [`ops/`](../../ops/README.md) rather than the repository root.

Contents

- [Getting around](#getting-around)
- [Home](#home)
- [Strategies](#strategies)
- [Strategy workspace](#strategy-workspace) (Build, Test, Run, Why)
- [Portfolio and bot detail](#portfolio-and-bot-detail)
- [Trade](#trade)
- [System pages](#system-pages)
- [Reading the numbers](#reading-the-numbers)
- [When something needs attention](#when-something-needs-attention)
- [Using the CLIs or an agent](#using-the-clis-or-an-agent)

## Getting around

After [setup](setup.md), open http://127.0.0.1:5175. Without Coinbase credentials every screen uses
deterministic demo balances and says so.

The left rail has four destinations
([ADR 0079](../decisions/0079-four-destination-shell-agent-panel-palette-tokens.md)).

| Rail item | Opens | Also holds |
| --- | --- | --- |
| **Home** | `/` with balances, live exposure, what needs attention and your bots | Data health (`/#data-health`) |
| **Strategies** | `/strategies`, the strategy library | Each strategy's workspace with Build, Test, Run and Why stages |
| **Portfolio** | `/deployments`, portfolios and every paper and live bot | Bot detail at `/deployments/{id}` |
| **Trade** | `/trade`, a one-off order ticket | |

**System**, at the bottom of the rail, opens Settings (`/settings`), Audit log (`/audit`),
Journal (`/journals`), Memory & why-trade (`/memory`) and Alerts (`/alerts`). Every route also works
as a direct link. Old `/research?strategy=` and `/deploy?strategy=` links redirect to the matching
workspace stage.

- **Command palette.** Press **⌘K** on macOS or **Ctrl+K** elsewhere, or click the search box. It
  jumps to any page, opens the agent or goes to **New strategy**. It only navigates and never
  creates, deploys or orders anything.
- **Agent.** The **Agent** button opens the operator chat in a side panel on any page. The same
  chat is available full-page at `/chat`. See [Operator chat](#operator-chat).
- **Theme.** The moon and sun button switches between dark and light. Until you choose, the app
  follows your operating system.
- **Live chrome.** Whenever a page shows live exposure or is composing a live order, an amber strip
  under the top bar reads `LIVE: …` with a warning icon, and an amber frame outlines the page. You
  see it on a live bot's page, on Trade in **Live** mode, and on a strategy's Run stage while the
  **Arm live trading** dialog is open. It never appears on paper-only views. The strip always
  says LIVE in words, so it does not rely on color.

## Home

Home ([ADR 0084](../decisions/0084-home-kpis-needs-attention-data-health.md)) answers two
questions. How am I doing, and what needs me? Each card loads on its own with its own error and
**Retry**, so a slow source never blocks the rest. The data catalog can take about 20 seconds and
the Coinbase portfolio call is also slow. A figure that cannot be known shows `—` with the reason,
never a guess. Home summarizes live bots but is not itself a live view, so it has no amber strip.
Live rows carry a **LIVE** tag instead.

- **Fleet entry banner.** Appears when the risk gate would refuse every new entry for a mode and
  quote currency, for example "Live USDC entries are blocked fleet-wide · BREAKER_MARK_MISSING".
  It names each blocking bot with a link, the exact record or rule responsible, and what clears it.
  If the check itself fails it says "Fleet entry health could not be checked" with **Retry**. It
  never hides a failure as healthy. See [Fleet entry health](#fleet-entry-health).
- **Header.** The Coinbase connection, every permission the key has (for example
  `View + Trade + Transfer`), and the age of the last balance snapshot. Extra permissions are
  reported, never treated as consent. **New order** opens Trade and **New strategy** opens the
  library. Without credentials a **Demo data** banner explains that the balances are a demo.
- **Spot portfolio value.** The newer of the current Coinbase reading and the latest snapshot,
  with the change since the oldest snapshot in the last 24 hours. A reading more than 10 minutes
  old says so. The headline adds USD, USDC and USDT 1:1, so it is an estimate. The line beneath
  it gives the exact total in each currency. Demo balances show no change because only live
  balances are recorded.
- **Available to trade.** The Coinbase available balance in the risk policy's quote currency, and
  **Reserved by live bots**, the allocated capital of running and paused live bots in that
  currency.
- **Live exposure.** Gross marked exposure of running and paused live bots per quote currency,
  the live bot count, and whether open positions have exit cover (`flat`, `protected`,
  `unprotected` or `protection unconfirmed`). It shows unknown when an open book has no
  complete price.
- **Bots.** Running, paused and needs-attention counts.
- **Spot portfolio value chart.** `1D`, `1W`, `1M` and `3M`. Gaps stay visible. See
  [Setup](setup.md#portfolio-snapshots).
- **Needs attention.** One list, with critical and live items first. Each item says what is wrong
  and links to where you fix it.
  - Paused bots, bots reporting a mismatch, and any status other than running, paused or stopped.
  - Tripped daily-loss or drawdown breakers. Reset them on the bot's page.
  - Live positions without exit cover at Coinbase, or with cover not yet confirmed.
  - While live bots run or are paused, missing Coinbase credentials (**Add credentials**) or no
    published risk policy (publish one with `thytrader-runtime set-risk-policy --confirm`).
  - Watched datasets whose latest download failed, is stuck, is stale or has gaps.
  - A research job that failed in the last week, for one of the 12 most recently updated
    strategies.

  Sources that are still loading or failed to load are listed under the items with their own
  **Retry**. "Nothing needs you right now" appears only after every source was read.
- **Your bots.** Running and paused bots, paper and live, with market, clock, position,
  protection, PnL and status. Stopped bots stay on Portfolio.
- **Holdings.** Your balances, largest first, with sortable columns. The ten largest show by
  default, with **Show all**. Balances under $0.10 collapse into one line. **Refresh balances**
  re-reads Coinbase, and a failed refresh keeps the last snapshot with the error. With a connected
  account, each coin row (not USD, USDC or USDT) offers two live actions for coins no bot manages
  ([ADR 0124](../decisions/0124-inventory-adoption.md)).
  - **Sell to USDC** shows the balance, how much bots already manage and how much is free to sell.
    After you choose a quantity and tick the live acknowledgement, the execution worker sells it at
    market on its next cycle. No stop or take-profit is placed.
  - **Adopt into bot** lists your valid strategies for that coin. Pick one, choose a quantity and
    tick the acknowledgement. The strategy starts **live** already holding the coins and buys
    nothing. On its next cycle the worker places the strategy's own stop and target.
- **Futures (read-only).** Appears once the worker has read your Coinbase futures (CFM) account.
  It shows whether futures are enabled, buying power, margin ratio, liquidation buffer and funding
  PnL in USD. Buying power is shared with your USDC spot balance, because Coinbase counts USDC as
  futures collateral. It is not extra money. An ownership section separates managed, mismatched,
  external and unknown positions. **Paper futures books (USD)** lists each paper futures book that
  is not stopped, with a warning chip (**Entries denied** or **Unknown evidence**) when something
  blocks its next entry. Once a live futures book exists, the heading reads
  **Managed futures books (USD)** and lists it too. **Refresh futures books** retries on its own. A failed
  refresh keeps the last good rows marked stale, and incomplete reads are never shown as an empty
  inventory. Nothing on this card starts a live futures book.
- **Fee tier.** Your tier, maker and taker rates, 30-day volume, and when Coinbase reported them.
- **Data health.** A disclosure at the bottom (open it directly at `/#data-health`). It lists
  watched datasets with coverage, newest candle and worker state, plus per-product
  **Data-source diagnostics**, which load only when opened.

## Strategies

The library at http://127.0.0.1:5175/strategies shows 10 strategies per page by default (choose
10, 25, 50 or 100). Each row shows the name, market (`BTC / USDC`) and clock, whether the saved
definition is valid, a progress pipeline, the latest backtest, and when it was last updated.

A strategy is one object you edit and save. There are no versions, drafts or publish steps
([ADR 0082](../decisions/0082-strategy-root-mutable-strategies-auto-snapshots.md)). The pipeline
chips are evidence, not a readiness verdict.

- **Build** means the saved definition is valid.
- **Test** means a backtest exists.
- **Paper** and **Live** show the newest deployment status in each mode.

**Mine / Research / All** chooses whose strategies you see
([ADR 0098](../decisions/0098-library-views-book-marks-portfolio-fills.md)). **Research** holds
strategies tagged `claude-research` or `research-*` by agent research. **Mine** holds everything
else and is where the library opens, so a burst of agent research never buries your own work. Tags
show as chips under each name. Click one to filter by it.

From the library you can do the following.

- **Create** a strategy from a template on any Coinbase spot **Market** (such as `BTC-USDC` or
  `BTC-USD`) and **Clock**. Both stay editable later in Build. New spot templates start at a
  minimum order value of one quote unit. Saved strategies keep their own minimum. A signal can
  still skip if a half fill at the protective limit would be too small to exit.
- **Clone** a strategy into a new one.
- **Import** a strategy definition JSON as a new strategy. Older exports with `version` or
  `status` keys still import, and those keys are ignored.
- **Delete** one or more strategies. Review the preview first. Deletion permanently removes
  the selected rules, associated research, unreferenced snapshots and portfolio sleeves.
  A running or paused bot blocks deletion. Stopped paper and live bots keep their orders,
  fills and the rules they used. Find them under Portfolio with the label “(deleted strategy)”.
  Each strategy reports its own result.

For bulk work from the CLI, tag what you create, then use
`thytrader-research list-strategies --tag TAG` (add `--origin research` or `--origin operator`)
or `bulk-delete-strategies --tag TAG --dry-run` followed by `--confirm`
([ADR 0094](../decisions/0094-research-honesty-and-agent-ergonomics.md)).

## Strategy workspace

The Live card shows the total closed trades across paper deployments only when all
their summaries have ledgers. If the total is unavailable, open each bot's full
history and check for outstanding orders before drawing conclusions.

Every strategy has one workspace with four stages, **Build · Test · Run · Why**
([ADR 0080](../decisions/0080-per-strategy-workspace-build-test-run-why.md)). A bar at the top shows
the name, market and Coinbase product id, clock, whether the saved definition is valid, and
whether you have unsaved changes.

**Snapshots.** Starting a backtest, study or bot takes an automatic snapshot of the saved rules,
identified by a `sha256:` fingerprint. Results and bots show **Current rules** when they used the
rules you have now, or **Earlier edit** when the strategy has changed since. **What changed** shows
a field-by-field diff.

### Build

Build (`/strategies/{id}`) edits the strategy in place. Rules read as IF / AND / OR rows in a
nested ALL / ANY / NOT tree. The right column shows **In plain English**, **Checks** (validation,
warmup, required data and a **How backtests simulate** disclosure), and **Save**.

You can save an incomplete or invalid strategy. Build lists the problems, and Test and Run refuse
to start until the saved definition is valid. Saves are revision-checked, so a stale browser tab
cannot overwrite newer edits. Saving never changes an existing backtest or a running bot.

**Indicators.** The **Kind** picker groups 53 indicators into Trend, Momentum, Volatility, Volume,
Statistical and Price, and you can type to search. Each parameter shows its allowed range and a
hint.

- **Offset (bars ago)** reads the indicator from that many completed bars earlier
  ([ADR 0086](../decisions/0086-indicator-catalog-expansion-and-offset.md)). A breakout can then
  compare the close with the *previous* bar's 20-bar high.
- Each side of a condition also has its own operand offset (0 to 500), counted in bars of that
  indicator's clock ([ADR 0099](../decisions/0099-operand-level-indicator-offsets.md)). Offsets add
  up, and summaries show the total, for example `(5 bars ago)`.
- Smoothed indicators such as EMA, RSI, ATR and MACD produce a first value early but keep settling
  for longer. Build tells you both numbers, for example "First value after 200 completed bars;
  settled after 891". Saving raises **Warmup bars** to the settled count, so where the data starts
  barely affects results ([ADR 0140](../decisions/0140-indicator-convergence-warmup.md)).
- An indicator on the decision clock that would need more than 10,000 bars cannot be declared.
- Supertrend, Parabolic SAR, OBV and A/D note that their running level depends on where the data
  starts.

**Exits.** Set a stop, a take-profit, an ATR trail and a time exit. A **Take profit** of **None**
exits only on the stop, trail, time exit or exit rule. Paper then rests no take-profit, and live
protects the position with one Coinbase stop-limit 5% through the stop. **Exit when** adds a rule
built like the entry conditions, for example *fast crosses below slow*. It is checked on every
closed bar after the entry fills and sells at that bar's close as a taker. The initial stop keeps
guarding the position and wins if the same bar hits it. Live cancels the protective order just
before the exit sell. The **EMA trend hold** template uses this shape.

**Shorts.** `entry.side` can be `long` or `short`. A live **spot** short sells coins you
already hold. The order requires enough base currency. A spot backtest models a synthetic short
without that inventory check. Futures use contracts and margin instead.

**Reference instruments** let a strategy watch up to three other markets without trading them, for
example "trade this coin only while BTC-USDC's daily close is above its EMA(100)". Add the
reference under Market and data (same quote currency, same or coarser clock), then pick it as an
indicator's **Instrument**. Only closed reference bars count. Paper and live bots need each
reference on the data watchlist before they start. While a reference is late or missing, the bot
skips new entries and keeps managing open positions. The **BTC regime gate** template uses this
shape.

**Futures strategies** ([ADR 0128](../decisions/0128-futures-backtest-model.md)). Set
**Instrument kind** to **Futures (CFM contract)** and enter the **Contract**, for example
`ETP-20DEC30-CDE`. Futures settle in USD. Three more fields appear.

- **Underlying** is the contract's root unit, from `thytrader-operator products --kind future`.
  `BIP` settles on BTC and `ETP` on ETH. A backtest or paper start refuses a mismatch.
- **Maximum leverage** is 1 to 20. The risk policy's ceiling also applies and the lower one wins.
- **Margin mode** is overnight only.

A futures strategy cannot add to positions or trade several markets. It can read USD-quoted
reference instruments. Switching back to **Spot** removes every futures field.

Build also lists advisory warnings, such as a short whose take-profit could fall to zero. They
never block saving or running.

### Test

Test (`/strategies/{id}/test`) runs backtests and studies on the current saved definition. The run
bar shows the verified dataset, the period (**Full coverage** unless you set dates), initial
capital, and maker and taker fees, with **Run a study** and **Run backtest**.

Every backtest uses one model ([ADR 0083](../decisions/0083-unified-backtest-model.md)), described
under **How backtests simulate** and at `GET /api/v1/research/backtest-model`. Fills are simulated
from candles. Results saved before this model (migration `0049`) were deleted on upgrade.
Strategies, snapshots and bots were kept.

- **Fees.** With Coinbase credentials, the fee fields prefill from your account's actual rates and
  stay editable. Hovering shows your next tier and your progress toward it. Without credentials
  they stay blank rather than inventing a tier.
- **Advanced options** hold fixed slippage, an optional **Spread stress (bps)** and custom dates.
  Without custom dates, the run uses the period every clock the strategy reads has covered. Each
  strategy's warmup is skipped at the start, so set the same dates before comparing two
  strategies.
- **Results** list every run for the strategy, each marked **Current rules** or **Earlier edit**.
  Opening one shows net return against buy-and-hold, max drawdown, trades, win rate, profit factor,
  the evaluated window, the equity curve, the modeled assumptions, the trade ledger and the
  fingerprints of the result, strategy, dataset and run.
- **Why so few trades?** follows signals through matched, rested, filled and expired, lists
  skipped signals with their reasons, and shows how positions closed.
- **Run a study** opens the study builder with out-of-sample holdout, walk-forward, parameter
  sweep and walk-forward optimization. A cross-market study's headline says "full-window", which
  is not an out-of-sample result.

Results are research evidence, not a promise. They have no Deploy button, and starting a backtest
never starts paper or live trading.

**Missing data.** Test and Run list every clock the strategy reads. When one has no verified
dataset or its newest bar is stale, the panel names it, for example
"No verified BTC-USDC × 2h dataset yet". **Download data…** asks for confirmation, then watches
that product and clock at its research ceiling and queues a download.

| Clock | History requested |
| --- | --- |
| 1m | 90 days |
| 5m | 1 year |
| 15m | 2 years |
| 30m | 3 years |
| 1h | 5 years |
| 2h and slower | 10 years |

Newest bars arrive first, so a usable dataset appears quickly and then grows back in time.
Coinbase may hold less history than requested. The CLI equivalents are `thytrader-data watch-add`
and `ingest`.

The standalone `/backtests` page lists results across all strategies, newest first.

### Run

Run (`/strategies/{id}/run`) has a **Paper** card and a **Live** card. Each lists this strategy's
bots with status, entry eligibility, performance, exposure and protection, a **Current rules** or
**Earlier edit** marker, and **Open bot →**.

- **Start paper deployment…** starts a new bot from the current saved definition after a
  confirmation. A backtest is never promoted into a bot.
- **Arm live trading…** opens a dialog whose confirm stays disabled until you tick "I understand
  this places real orders on Coinbase with real money". Live resume asks the same.
- The Live card's preflight lists Coinbase credential presence, whether a risk policy is
  published, the available balance in the quote currency, whether the policy allocates capital to
  this strategy, and the clock and order feed status. Anything unreadable shows **Unknown**. It is
  information, not a readiness verdict, and it does not gate arming.
- **Update bot…** moves a bot on an earlier edit to the current rules with a managed stop followed
  by a new start, confirming each step.
- Pause, resume, stop and flatten use the lifecycle dialog.

A start never stops to ask for advice. The confirmation shows any warning instead, for example
that the market is younger than the strategy's warmup, in which case the bot waits for enough
history before it enters. To have such starts refused, turn on the risk policy's opt-in start
safeguards ([ADR 0142](../decisions/0142-opt-in-start-safeguards.md)).

**Fees for paper.** Paper starts and paper tickets accept optional maker and taker rates. Left
blank, a new paper bot uses your Coinbase account's rates. If those cannot be read, the start is
refused rather than guessed, and you can enter rates yourself. Live always uses the fees Coinbase
records.

**Futures.** A futures strategy runs as a **paper book** in the browser
([ADR 0129](../decisions/0129-paper-futures-books-and-shared-collateral-risk.md)). Its Paper card
requires **Paper starting cash (USD)**, **Maker fee rate**, **Taker fee rate** and
**Fee per contract (USD)**. The rates prefill from your Coinbase futures tier when Coinbase reports
one. **Quote fee per contract from Coinbase** requests a one-contract order preview, which places
no order. The per-contract fee is only the **fixed** part of Coinbase's commission, for example
$0.11 per contract. The percentage rate is charged on top, so never enter the preview's all-in
commission there ([ADR 0133](../decisions/0133-cfm-supervised-trade-evidence-and-fixed-contract-fee.md)).
Nothing is defaulted. Without evidence the fields stay blank. A refusal such as
`FUTURES_POLICY_UNSET` or `FUTURES_PAPER_CAPITAL_EXCEEDED` shows the server's reason.

The Live card does not arm futures. Use the runtime CLI or HTTP API to start a live futures book.

```bash
uv run thytrader-runtime start --mode live ... --fee-per-contract USD \
  --futures-capital-usd USD --i-understand-live --i-understand-live-futures --confirm
```

The capital must fit the risk policy's live futures envelope. To move a live futures bot to new
rules, stop it and start the current rules from the CLI. See the
[runtime skill](../../skills/thytrader-runtime/SKILL.md) for every flag.

### Why

Why (`/strategies/{id}/why`) shows the per-bar decision timeline across every bot of the strategy,
newest first ([ADR 0087](../decisions/0087-per-bar-decision-timeline.md)). Choose **All bots** or
one bot, and filter by **All / Trades / Blocked / No signal**.

Every completed bar a bot processed has a row that says what it decided and why.

- When the entry rule ran, each condition shows its actual value against the threshold, for
  example "No trade: RSI(14) 47.21 needs ≥ 50".
- When it did not run, the row gives the reason, such as cooldown, max open positions, warming up,
  entry order working, paused, stopped, data gap, order feed down, or catch-up after downtime.
- A blocked entry shows the risk verdict with the existing exposure, the proposed amount, account
  capital and the cap. A healthy bot can still have a correctly refused entry, so diagnose before
  changing a limit.
- A closed position shows its exit reason (stop, trail, target, time, signal or flatten).
- Linked orders, fills and trade reasons appear inside the bar that created them. Replacing a
  protective order keeps the book **Holding** and does not count as a canceled entry.

The same timeline appears on each bot's page. It keeps the newest 20,000 decisions per bot for up
to 180 days. "Decision history is unavailable" means the API has no database.

## Portfolio and bot detail

### Portfolios

Portfolios sit at the top of **Portfolio** (http://127.0.0.1:5175/deployments)
([ADR 0088](../decisions/0088-portfolio-model-and-portfolio-backtest.md),
[ADR 0091](../decisions/0091-portfolio-deployment-limits-and-manager-proposals.md)). A portfolio is
a set of sleeves, each one strategy with a capital weight, plus a cash reserve, shared limits and
manager settings. It is either **Paper** or **LIVE**, never both. Mode and quote currency are fixed
at creation.

**New portfolio…** asks for name, mode, quote currency, capital and cash reserve. The card shows
deployment state, capital, allocated share, cash reserve, sleeve count, and once started the run's
equity, profit or loss and exposure.

**Start portfolio…** starts one bot per sleeve with weight × capital. Paper uses paper cash and
live uses allocated capital. The confirmation lists each sleeve's capital, and live also needs the
real-orders checkbox. If any sleeve is refused, nothing starts and each reason is listed.
**Pause all**, **Resume…** and **Stop…** act on every sleeve.

Four tabs follow.

- **Sleeves.** Each sleeve's strategy, weight, market, clock, capital, bot and issues, with
  per-sleeve **Start…**, **Pause**, **Resume…** and **Stop…**. **+ Add sleeve from a strategy**
  opens a picker. **Edit weights** edits all weights and the reserve together and refuses more than
  100%. Sleeves with a linked paper or live twin show a **Paper vs live** fill comparison.
- **Portfolio backtest.** Runs a combined backtest and shows equity against an equal-weight
  buy-and-hold basket, return, drawdown, best single sleeve, idle capital, Sharpe, contribution,
  correlations and overlap. Sleeves are simulated independently. Portfolio caps and cross-sleeve
  interactions are not simulated, and the result says so.
- **Manager.** Proposals from an external manager agent (rebalance, pause or resume a sleeve, add
  a sleeve) with reasons and evidence. You can **Decline**, **Ask why** (drafts a question in the
  Agent panel without sending it) or **Approve…**. Approving a live resume needs the real-orders
  checkbox. Below are the mandate and permissions and an append-only journal of every change.
  On paper, rebalances within the weekly budget apply on their own. On live, every rebalance waits
  for you. The manager never places orders. It runs outside ThyTrader through the
  [portfolio skill](../../skills/thytrader-portfolio/SKILL.md).
- **Limits.** Max total exposure, max per asset, optional daily loss and drawdown stops, and the
  breaker readings. Every sleeve's new entries must fit these caps. A tripped stop pauses every
  sleeve and stays latched. **Reset breaker…** clears it and re-baselines, and sleeves stay paused
  until you resume them.

Every change is revision-checked. If someone else changed the portfolio first, the page reloads it
and says so.

**Create a portfolio from a file.** Agents can save a portfolio and its sleeves in one call
([ADR 0101](../decisions/0101-atomic-portfolio-creation-with-sleeves.md)). Replace the example ids
with real strategy ids.

```json
{
  "name": "Core",
  "mode": "paper",
  "capital_quote": "1000",
  "cash_reserve_fraction": "0.2",
  "sleeves": [
    {"strategy_id": "01a0f000-0000-7000-8000-000000000101", "weight_fraction": "0.5", "note": "BTC"},
    {"strategy_id": "01a0f000-0000-7000-8000-000000000102", "weight_fraction": "0.3"}
  ]
}
```

```bash
uv run thytrader-portfolio create --file portfolio.json --confirm
```

The file also accepts `quote_currency` (default USDC), `limits` and `manager`, and CLI flags
override them. Up to 32 strategies are allowed, all quoted in the portfolio's currency. Weights plus
reserve must not exceed 1. If any sleeve is refused, nothing is created. Creating a portfolio never
starts trading, even for `"mode": "live"`. Use `thytrader-runtime portfolio-start` for that.

### All bots

Below the portfolios, **All bots** lists every deployment grouped as **Needs attention**,
**Running**, **Paused** and **Stopped**, with an **All / Paper / Live** filter and 50 rows per page.
Each row shows the strategy name (or "Discretionary order"), a **Paper** or **LIVE** chip, market
and clock, position, protection, net PnL and status.

The header counts bots across the whole inventory and totals allocated capital, equity and
exposure per quote currency. Money is never totaled across paper and live, or across USD, USDC and
USDT. Paper futures books carry a **Futures · USD · paper** badge and are totaled on their own.
Anything that cannot be computed truthfully shows `—` with the reason.

**Fleet controls** also live on this page. See [Fleet controls](#fleet-controls).

### Bot detail

Bot detail (`/deployments/{id}`) is tied to the snapshot the bot started with.

- **Header.** Strategy, mode, a link to the workspace, a **Current rules** or **Earlier edit**
  marker with **What changed** and **Update bot…**, market, clock, status, instruction and
  revision. **Next evaluation ≈** shows when the next bar closes. A held worker lease is
  coordination state, not proof the worker is healthy.
- **Controls.** **Pause entries…**, **Resume entries…**, **Stop…** (managed stop, or stop and
  flatten) and **Flatten remaining exposure…** when a managed stop left something open. A stopped
  bot never offers Resume. If the bot's data is incomplete or a change is uncertain, controls stay
  disabled until a refresh succeeds.
- **Cards.** Capital and performance equity, PnL, position and protection, and the latest signal.
- **Orders & fills**, each with its own paging.
- **Decisions**, the same timeline as Why.
- **Data windows**, the history each clock read and, when the venue returned less, where it really
  started.
- A breaker banner with **Reset breaker latches…** when a breaker has tripped.
- **Positions & protection**, links to backtests and to **Execution quality**, other bots of the
  same strategy, **Capital breakdown** and **Exact configuration**.
- **Paper/live twin** pairs this bot with an opposite-mode bot on identical rules for fill
  comparison. See [Paper versus live fills](#paper-versus-live-fills).

A futures bot adds a **Paper futures book (USD)** card with the bound contract, side and
contracts, entry and mark price, equity, cash, notional, leverage against the policy maximum,
initial and maintenance margin, liquidation buffer and price, and funding. Reasons that deny new
entries are listed in plain words. Unreadable figures read **Unknown, not zero**. All amounts are
in USD.

### Stopping, pausing and flattening

Saving or backtesting a strategy is not deploying it. Deploy, pause, resume and stop are always
explicit, on the Run stage, on bot detail or through `thytrader-runtime` with the gates in
[Safety](safety.md).

- **Pause** stops new entries. Protection stays and daily-loss and drawdown baselines are not
  reset.
- **Stop** defaults to a **managed shutdown**. Protective orders stay and any remaining position
  still counts toward account risk until it is closed.
- **Flatten** is a separate, explicit choice. It cancels protective orders first, exits at market,
  then cancels any remainder, and ends `stopped` and flat. It may settle asynchronously.
- If Coinbase rejects a live protective order, the bot pauses once with
  `PROTECTIVE_SUBMIT_REJECTED` and retries back off instead of repeating every cycle.
- After a data mismatch is repaired, resume the bot explicitly (with the live acknowledgement for
  live bots) and check its next decision.

## Trade

**Trade** (http://127.0.0.1:5175/trade) places a one-off long or short with a stop loss and take
profit. It uses the same intent, risk check and broker path as
`thytrader-runtime place-order --confirm`.

The form has a **Paper / Live** switch, product, side, order type (post-only limit or marketable),
clock, limit price, quantity or quote amount (exactly one), stop loss, take profit, paper fee
assumptions and an optional note. The **Review** panel shows entry, maximum loss at the stop and
reward to risk, computed exactly from your numbers before fees. It shows whether a risk policy is
published and warns when the stop or target is on the wrong side of the entry. The server still
checks every order.

**Live** turns on the live chrome. **Review live order…** opens a confirmation whose **Send** stays
disabled until you tick the live acknowledgement. Live shorts need coins you already hold. A
timeout is looked up by client order id and never re-sent.

**Adopt holdings** (live only) takes over coins you already hold instead of buying. The ticket shows
your balance, how much bots manage, how much is free to adopt and the latest closed-candle price.
Enter a quantity or keep **All unmanaged**, plus a stop below and a take profit above that price.
After you tick the acknowledgement, a discretionary book adopts the coins and places your stop and
take profit on Coinbase. The CLI equivalent is
`thytrader-runtime place-order --mode live --entry-kind adopt`.

## System pages

### Settings

Settings (http://127.0.0.1:5175/settings) edits the non-secret settings in `thytrader.yaml`. They
are YOLO on or off with its tiers (`data`, `research`, `paper`, `live`), log level, worker
intervals, market-data lookback, default ingest product and notification provider. Changes apply
without a restart. YOLO never skips the live acknowledgement.

The Coinbase section sets, rotates or clears your Advanced Trade credentials. Keys stay on the
server, the form clears itself before sending, and nothing ever reads them back. LLM keys for the
operator chat are entered in the Agent panel, not here.

### Alerts

**Alerts** (`/alerts`) lists open and recently resolved safety alerts. See
[Safety alerts](#safety-alerts).

### Journal and memory

The Journal (http://127.0.0.1:5175/journals) shows facts, lessons and notes stored by experiential
memory, each with its origin. Why-trade records are on **Memory & why-trade** (`/memory`) and below
the Trade ticket. Add journal entries with `thytrader-memory add-journal --confirm`.

### Operator chat

Click **Agent** on any page, or open http://127.0.0.1:5175/chat. Both are the same chat with the
same gates. Enter an API key for OpenAI or an OpenAI-compatible endpoint. This is not a Coinbase
form, and a Coinbase address is refused as the endpoint. The key is held in the API process only
and is cleared when the API restarts. `thytrader-operator chat-status` reports whether one is set
and never prints it.

The chat uses the same gated skill lanes as `ops/`. Read-only diagnosis runs immediately. Data,
research, runtime and memory changes wait for your confirmation in the app. Live start, live resume
and live orders also need the live acknowledgement checkbox.

## Reading the numbers

ThyTrader shows a number only when it can back it up. When a price, balance or piece of accounting
is missing, the value reads unknown or `—`, never zero, and new entries stay blocked until it is
resolved.

### Spot and futures totals

Home's **Spot portfolio value** and **Spot holdings** cover Coinbase spot balances only. They
exclude futures and pending transfers. USD, USDC and USDT are listed separately, and the headline
is a USD-pegged estimate. Coins are valued through their `<coin>-USD` market. Dust is valued, not
dropped.

The Futures card shows the cash, margin and buying power Coinbase reports for futures, with an
observation time and stale warning. Those figures are not additive to spot. Cash and collateral can
overlap, pending transfers are not credited, and period PnL is not extra equity. ThyTrader does not
yet show an authoritative combined Coinbase account total.

### Live performance

Bot detail and `thytrader-operator performance --deployment-id UUID` report return and maximum
drawdown against the bot's **performance capital**
([ADR 0107](../decisions/0107-capital-normalized-live-performance.md)). That figure is fixed when
the bot starts with an allocation, or at its first known positive balance when it has none. Later
rebalances change sizing without resetting the percentages. `thytrader-runtime show UUID` shows it
as `capital.performance_capital_quote`.

For example, a 100 USDC budget and a 5.5 USDC loss including fees reads −5.5% return and 5.5%
drawdown. The worst drawdown is kept through recovery and restarts. It combines fill events and
worker observations, not a full candle-by-candle equity curve. Resetting a breaker clears the latch
without erasing the peak, and the bot stays paused.

Each bot's allocation, each portfolio's limits and the account-wide risk limits bind separately.
Account risk capital is the observed quote balance plus managed inventory cost and quote reserved
by working buy orders.

### Marks and PnL

There are two price sources, and they need not agree.

- The **Performance PnL · preview valuation** card on bot detail asks market data for a current
  price. Each book shows the source, price, candle close, observation time and whether the price
  was used. **Stale · Not used** means current PnL, return and exposure stay unknown. A flat book
  shows `not_required`. If the request fails, the card says **journal-local fallback** instead.
- **Position uPnL** and Portfolio sleeve marks use the close the worker last evaluated (ADR 0098).
  A later preview of the same candle may show a revised close.

Recorded facts (closed trades, realized PnL, paid fees) stay visible even when current marks are
unknown. Paid fees are already included in net PnL. Open-book PnL figures share the bot's cash and
must not be summed. Futures funding and other non-fill cash can keep per-book totals from adding up
to the bot total, and the card warns when that happens.

**Unrealized PnL** on an open book uses the last evaluated bar's close. **Net** subtracts the entry
fees for the quantity still held. Future exit fees are not included. Without fee evidence the
figure is labeled **gross**. Without an evaluated bar it shows `—`.

### Position state and protection

Books are described by their position state, not the worker's internal phase
([ADR 0097](../decisions/0097-runtime-parity-and-observability.md)). Once an entry fills and its
stop and target rest, the book reads **Open · protected (TP/SL resting)**, or **(stop resting)**
without a take-profit. **Exiting** appears only while an exit is actually being sent.

Protection badges read **Worker stop** for paper, **Order state fresh** for live, or **Unverified**
([ADR 0112](../decisions/0112-quantitative-protection-evidence.md)). Live coverage counts as fresh
only when enough open stop quantity of the right kind was actually observed at Coinbase within the
last 120 seconds ([ADR 0119](../decisions/0119-venue-order-observation-provenance.md)). Local
bookkeeping never refreshes it. Even fresh coverage is shown in amber and marked
**venue geometry not independently verified**. Partial or take-profit-only orders cannot provide
full stop cover. These are reporting rules. They never pause a bot or place an order.

When several exits are due on the same bar, paper follows the backtest order. Stop first, then a
take-profit the bar touched, then the exit rule, then the time exit.

### Paper versus live fills

A paper post-only entry fills when a closed candle with trading volume touches its limit.
A zero-volume bar cannot fill a resting entry or take-profit. A live order fills only when
Coinbase matches it. To compare, link a paper bot and a live bot with the same rules
snapshot, market and clock using **Paper/live twin** on bot detail
([ADR 0102](../decisions/0102-explicit-paper-live-twin-links.md)).

```bash
uv run thytrader-runtime show-twin BOT_ID
uv run thytrader-runtime link-twin BOT_ID --counterpart-deployment-id OTHER_BOT_ID --confirm
uv run thytrader-runtime unlink-twin BOT_ID --counterpart-deployment-id OTHER_BOT_ID --confirm
```

Each bot has one partner. Linking never starts, stops or trades either bot, and always needs
`--confirm`. `thytrader-operator portfolios` and the portfolio **Paper vs live** panel then compare
fill rate, fill price against the limit and time to fill.

## When something needs attention

### Safety alerts

Read alerts on **Alerts** (`/alerts`), with `uv run thytrader-operator alerts`, or at
`GET /api/v1/operator/alerts`. The feed keeps open and recently resolved book failures, breaker and
mismatch pauses, protection problems, missed decision deadlines and stale worker evidence
([ADR 0115](../decisions/0115-durable-safety-alerts-and-supervision.md)). Reading alerts never
changes anything.

An alert resolves only after its condition is rechecked with complete evidence. Missing or partial
data counts as unknown, not recovered. A triggered live stop stays open until Coinbase confirms
what happened to the order, and alerts never turn it into a market order.

Repeated failures pause a book's new entries. The pause survives restarts and names the last error
type. Reconciliation and exits keep running. Nothing resumes automatically. Use the runtime lane to
resume after review.

Alerts are stored even when `notify_provider` is `none`. With a webhook configured, delivery
retries a bounded number of times outside trading cycles. Receivers should deduplicate on the alert
UUID, and delivery is not guaranteed.

### Fleet entry health

One bad record can make the risk gate refuse every new entry for a whole mode and quote currency,
while each bot only logs its own `entry_blocked` decision. ThyTrader checks for that across the
fleet ([ADR 0130](../decisions/0130-fleet-entry-health.md)).

- `uv run thytrader-operator fleet-health` (or `GET /api/v1/operator/fleet-health`) reports, for each
  mode and quote currency with a running or paused bot, whether entries are admissible (`yes`,
  `blocked` or `unknown`), the reason codes, and the exact books and records responsible. It also
  flags blocked or skipped reasons that recur across bots in the last 24 hours.
- `readiness` and `risk` include the same result.
- The execution worker raises one `FLEET_ENTRIES_BLOCKED` alert per blocked scope. It is sent once
  the block has lasted `THYTRADER_ALERT_ENTRY_BLOCK_GRACE_SECONDS` (default 300), so a brief blip
  does not page you.
- Home shows the [fleet entry banner](#home).

### Fleet controls

**Fleet controls** on Portfolio, `thytrader-runtime fleet-*` and `/api/v1/fleet-control` act on
every paper bot, every live bot, or both
([ADR 0117](../decisions/0117-truthful-inventory-and-fleet-controls.md)). Each action starts with a
read-only preview of the affected bots, their revisions and any remaining positions. An unreadable
position stays unknown, not flat.

- **Disarm** blocks new starts and entries until **Rearm**. It does not pause, cancel or flatten
  anything, and exits and protection keep running.
- **Stop** records a managed stop for each previewed bot. Protection stays.
- **Flatten** exits positions and needs the live acknowledgement for live bots. Bots exit
  asynchronously, so check each one before calling it flat.
- **Rearm** lifts the disarm. It does not resume paused or stopped bots.

Your confirmation applies only to the preview you reviewed. A bot whose revision changed is
reported as a conflict and left alone. After a timeout, repeat the identical request. It carries
the same idempotency key and is applied once. The disarm survives restarts.

### Unresolved accounting

Sometimes a canceled order turns out to have filled, or a fill arrives without the position record
it needs. The worker then keeps protection in place and refuses to call the book flat. Reports mark
it **Unverified**, leave dependent PnL, equity and exposure unknown, and
`thytrader-operator performance` reports `ACCOUNTING_UNRESOLVED`.

Diagnose with `thytrader-runtime show UUID`, `thytrader-operator reconciliation`,
`thytrader-operator readiness` and `thytrader-operator venue-reconciliation`. Report what is
unresolved. Do not resume, reset a breaker or edit fills to make the message go away. None of these
reports place orders or repair records.

### Missing or late data

Missing required candles pause a bot. A complete archived dataset does not prove a bot's live
window is healthy, so check its Decisions and the reconciliation reports. Between bars and while
data warms up, the worker keeps protecting each open book using that book's own market data. It
does not lift a pause you set, and it never swaps a committed exit for fresh protection.

## Using the CLIs or an agent

Every browser action has a confirmation-gated CLI and HTTP equivalent. The maintained reference for
commands, flags, gates and report fields is [`skills/README.md`](../../skills/README.md). Start with
its lane table, then read the lane's `SKILL.md`. Run every `uv run thytrader-*` command from the
repository root. Before using CLIs that change things against the Compose stack, copy the
installation token as described in [Setup](setup.md#using-the-clis-with-the-compose-stack).

An agent operating a running instance should open [`ops/`](../../ops/README.md). Agents never
scrape logs, query PostgreSQL directly or print `.env`.

After updating ThyTrader, run `make run`. It rebuilds every service and applies new migrations. If
health still reports a schema or ops-contract mismatch after rebuilding the latest `main`, report it
rather than bypassing the readiness check.
