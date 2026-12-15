# Safety

ThyTrader can place real, irreversible orders on Coinbase. This page explains what protects you,
what you still have to decide yourself, and what ThyTrader does not do.

Nothing here makes trading safe. ThyTrader does not judge whether any strategy, loss limit or
position size is sensible for your money. Those numbers are yours to set.

## Network exposure

- Compose publishes service ports on `127.0.0.1`. The defaults are the web UI on `5175`, the API on `8200`
  (or your `THYTRADER_API_PORT`) and PostgreSQL on `5439`.
- The API refuses to start on a non-loopback address outside the Compose network. Setting
  `THYTRADER_ALLOW_REMOTE_ACCESS` does not change that. It is reserved for a future mode.
- The Compose API rejects requests whose `Host` or `Origin` is not a loopback name.
- There is no login on a loopback install. Anyone who can run commands as your user on this
  machine can use ThyTrader. Treat the machine itself as the security boundary.
- To use ThyTrader on a remote machine, connect with SSH port forwarding. Do not publish the ports.
  Safe public exposure would need TLS, user authentication, secure sessions and rate limiting,
  and ThyTrader does not provide those.

## The installation token and browser sessions

The Compose API requires an installation token on every request that changes something. The API
generates it on first start and stores it in the credentials volume with owner-only permissions.
The web server adds it to proxied requests on the server side, so it never reaches your browser.
The browser also needs a CSRF session for each change, which the app handles for you. The
`thytrader-*` CLIs send the token automatically once they can read it (see
[Setup](setup.md#using-the-clis-with-the-compose-stack)).

Read-only requests and `/health` do not need the token. Never paste it into a command, a chat or
a bug report.

## Secrets

- Coinbase keys stay on the server. They never appear in the browser, logs, error messages,
  support bundles or agent output. Settings (`/settings`) and the
  `thytrader-runtime set-coinbase-credentials` and `clear-coinbase-credentials` commands are
  write-only. Reading them back only says whether a key is configured.
- Saving Coinbase credentials does not arm live trading.
- A key with View and Trade permissions is enough. Extra permissions are accepted and reported.
  They never count as consent to skip arming, risk checks or confirmation.
- The operator chat's LLM key lives only in the API process and is lost when the API restarts.
  It is not a Coinbase credential. Never paste a Coinbase key into the Agent panel or `/chat`.
- `.env` and `.thytrader-credentials/` are ignored by Git. `.env.example` holds names and
  placeholders only. `thytrader.yaml` is tracked and must never contain a secret.
- `make run` never prints credentials or connection URLs.
- The generated local PostgreSQL password is a fixed development default. See
  [Setup](setup.md#the-local-database-password) to set your own.

## Confirmation and live arming

- `thytrader-operator` is read-only. It cannot place, edit or cancel orders or arm live trading.
- CLI mutations normally require `--confirm`. In the browser, follow the confirmation prompt.
- **YOLO** lets you skip `--confirm` for chosen tiers (`data`, `research`, `paper`, `live`). It is
  off by default. Turn it on in Settings or `thytrader.yaml`
  ([ADR 0055](../decisions/0055-yaml-settings-runtime-reloadable-yolo.md)).
- Some actions always need `--confirm`, whatever YOLO says. They include live futures starts, adopting or selling
  held coins, live place-order, publishing a risk policy, changing settings, setting or clearing Coinbase
  credentials, resetting breakers, linking or unlinking twins, fleet controls, `--local`
  research, and the portfolio, memory and desk lanes.
- Live start, live resume and live orders also need `--i-understand-live`. Over HTTP that is
  `i_understand_live: true`, and the API answers `428` without it. YOLO never supplies it.
- Starting a futures strategy live also needs `--i-understand-live-futures`, on top of
  `--i-understand-live` and `--confirm`.
- In the browser, the live confirm button stays disabled until you tick "I understand this places
  real orders on Coinbase with real money". The Agent panel and `/chat` have the same checkbox
  ([ADR 0078](../decisions/0078-live-readiness-http-ack-venue-reload-definite-rejects.md)).
- The playbook never starts live. Memory changes never use YOLO.

## Skill lanes

Operator, data, research, runtime, portfolio, playbook, memory and desk are separate lanes, each
with its own CLI. Permission in one is not permission in another. Reading health does not allow
trading, and research does not allow deploying. See [Operate](operate.md) and
[`skills/README.md`](../../skills/README.md).

## How orders are handled

- A strategy signal or a manual trade creates an **order intent**. It goes through the risk check
  before anything is sent to Coinbase.
- The intent is saved before submission, with a unique client order id.
- A network timeout does not prove an order failed. ThyTrader looks the order up by its client
  order id and never resubmits blindly.
- After a restart, a bot resumes only once balances, open orders, fills and local state agree.
  Fill pages from Coinbase that are cut short or unreadable are treated as failures, never as
  complete ([ADR 0059](../decisions/0059-coinbase-list-fills-cursor-pagination.md)).
- New risk is blocked when market data is stale or a required connection is unhealthy.
- Missing candles are never invented. A period with no trades becomes a flat, zero-volume bar at
  the previous close, and research results count and disclose those bars.

## The risk policy

- A fresh install cannot start a live bot or place a live order until you publish a risk policy
  (`LIVE_REQUIRES_PUBLISHED_POLICY`). The built-in default is a wide envelope meant for paper
  research. It is not a safe live default.
- The policy gates **entries** only. It covers allowed products, slot caps, exposure fractions,
  a daily loss limit per UTC day, per-strategy drawdown, entry and cancel rate limits and a
  reference-price collar. Protective exits never pass through these gates.
- The risk policy accounts for USD, USDC and USDT separately. Home can still show an
  estimated portfolio value using assumed pegs.
- `set-risk-policy --confirm` replaces the whole active policy. Leaving out an optional limit
  removes it. Read `show-risk-policy` first and carry over every limit you want to keep. Earlier
  policy versions are kept unchanged.
- `thytrader-operator risk` shows optional quantity, notional and reserve limits as configuration.
  They are not balances.

## Unknown is never zero

When ThyTrader cannot read a balance, a price or the accounting for a position, it treats the
value as unknown and blocks new entries. It never reports or adds it as zero. Exits and
protection keep working.

The daily loss limit needs real evidence of where the UTC day started. A late restart cannot
relabel current equity as the opening value. A book that was flat at midnight can prove that from
its fills. A book holding coins overnight needs the actual closing price for each product at
midnight. Without that evidence, new entries are denied. Resetting a breaker latch does not create
the missing evidence ([ADR 0120](../decisions/0120-verified-risk-opening-evidence.md)).

## Exits and protection

- Spot strategies normally enter with post-only limits. The simulator models take-profits as
  maker fills. Live brackets do not guarantee maker fees, and stops can execute as taker.
- A stop-limit can rest unfilled if the price gaps through its limit. Live protective stops are
  placed as stop-limits 5% through the stop price, so a fast gap can still leave you exposed.
- A signal exit cancels the protective order before its market sell, so the position is briefly
  unprotected.
- A live spot short sells coins you already hold. Futures shorts use margin and carry
  liquidation risk.

## Fleet controls

Portfolio (`/deployments`) has fleet controls that act on every paper or live bot at once. They
are deliberately separate actions
([ADR 0117](../decisions/0117-truthful-inventory-and-fleet-controls.md)).

- **Disarm** blocks new starts and entries. It never closes positions, and exits and protection
  keep running.
- **Stop** records a managed stop. Protection stays in place.
- **Flatten** exits positions. It is explicit and needs the live acknowledgement for live bots.
- **Rearm** lifts the disarm. It is explicit, and live needs the acknowledgement. It does not
  resume paused bots.

Each action starts with a preview of the affected bots. Confirmation applies only to that
preview, and a bot that changed in the meantime is reported as a conflict, not commanded.

A recorded command is not proof of a fill at Coinbase. Check each bot afterwards.

## Futures

Futures are in early support. Backtests and paper futures books run from the browser. A live
futures book starts through the CLI or HTTP API with both live acknowledgements and a USD capital
limit from the risk policy. Coinbase counts your USDC spot balance as futures collateral, so
live USD and USDC spot entries pause while futures are in use or their state is unknown, unless a
declared reserve covers the margin. See the known gaps in [`AGENTS.md`](../../AGENTS.md) for what
is not yet supported.
