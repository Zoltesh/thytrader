# Setup

ThyTrader runs on your own machine as a Docker Compose stack. Every port it publishes is bound to
`127.0.0.1`, so nothing is reachable from your network unless you change that yourself.

## What you need

- Docker with the Compose v2 plugin (`docker compose`, not the old `docker-compose`).
- [`uv`](https://docs.astral.sh/uv). The first `make run` uses it to fetch Python 3.14 and the
  project's dependencies on your host.
- `make`, or run the underlying script directly (shown below).
- About 8 GB of RAM is comfortable for the default two research workers.

Coinbase credentials are optional. Without them ThyTrader shows deterministic demo balances and
paper bots trade synthetic demo candles.

## First run

```bash
git clone https://github.com/Zoltesh/thytrader.git
cd thytrader
make run
```

`make run` is a thin wrapper around `uv run python scripts/setup_local_stack.py`. It does the
following, in order.

1. Checks that `docker compose` works.
2. Writes local database settings into the ignored `.env` file. Other lines in `.env` are left
   alone.
3. Builds the images.
4. Starts PostgreSQL and waits for it to be healthy.
5. Runs the Alembic migration as a one-shot service.
6. Starts the API, the four workers and the web UI, and waits for every health check.

It never prints credentials or connection URLs. When it finishes you will see
`ThyTrader is ready at http://127.0.0.1:5175.`

| Service | Address |
|---|---|
| Web UI | http://127.0.0.1:5175 |
| API readiness | http://127.0.0.1:8200/health/ready |
| PostgreSQL | `127.0.0.1:5439` |

After pulling new code, `make run` rebuilds the images and applies pending migrations. On an
existing installation, review the changes and back up persistent data before upgrading. Plan for
the workers to restart. Stopping a worker does not cancel resting exchange orders.

### The local database password

Unless `.env` already sets `THYTRADER_PG_PASSWORD`, the generated database settings use the
fixed development password from `compose.yaml`. Other local users can connect to the loopback
port. Set a unique `THYTRADER_PG_PASSWORD` in `.env` **before the first run**, especially on a
shared machine. Changing that setting later does not rotate the password in an existing database.
Coordinate any later rotation with the database role and the connection settings.

`make run` refuses to overwrite a `THYTRADER_DATABASE_URL` it did not write. It also refuses
duplicate database keys in `.env` rather than guess which one you meant. A URL from older
releases that pointed at port `5433` is updated to `5439` automatically.

### Changing the API port

The API listens on `8200` unless you set `THYTRADER_API_PORT` in `.env`. Compose applies the same
value to the API, its host port, its health check and the web UI's proxy. Run `make run` again
after changing it.

The `thytrader-*` commands find the API from `--base-url`, then `THYTRADER_API_BASE_URL`, then
`THYTRADER_API_HOST` and `THYTRADER_API_PORT`, so they follow your change. `curl` does not. Export
the address once and use it everywhere.

```bash
export THYTRADER_API_BASE_URL=http://127.0.0.1:8200   # use your port
curl -sS "$THYTRADER_API_BASE_URL/health/ready"
```

## Using the CLIs with the Compose stack

Run every `uv run thytrader-*` command from the repository root.

Read-only commands such as `uv run thytrader-operator health` work immediately. For a command
that changes state through the Compose API, a host CLI also needs the **installation token**.
The API generates it inside the credentials volume. The web server already has access.

For a default installation on a trusted host, copy the token into the ignored credentials
directory. Run this from the checkout for that installation. It replaces any existing local
token only after a successful read. If you already supply `THYTRADER_INSTALLATION_TOKEN` or use
a custom `THYTRADER_CREDENTIALS_DIR`, use your installation’s configuration instead.

```bash
(
  set -eu
  umask 077
  mkdir -p .thytrader-credentials
  tmp=$(mktemp .thytrader-credentials/.token.XXXXXX)
  trap 'rm -f "$tmp"' EXIT
  docker compose exec -T api cat /var/lib/thytrader/credentials/.installation-token > "$tmp"
  test -s "$tmp"
  mv "$tmp" .thytrader-credentials/.installation-token
)
```

The CLI sends the token automatically. A stale copy can cause HTTP 401 after the credentials
volume is recreated. Repeat the copy for the same installation. Never display the token or
paste it into a command or chat.

## Coinbase credentials

You can add, rotate or clear Coinbase Advanced Trade credentials in three ways.

- **Settings** in the browser (http://127.0.0.1:5175/settings). This is the simplest option.
- `uv run thytrader-runtime set-coinbase-credentials --api-key-name NAME --private-key-file
  PATH --confirm`, or `clear-coinbase-credentials --confirm`. The private key is always read from
  a file, never from the command line.
- `THYTRADER_COINBASE_API_KEY_NAME` and `THYTRADER_COINBASE_API_PRIVATE_KEY` in `.env`, followed by
  `make run`. Set both or neither.

Keep them in one place so you always know which key is active. Credentials saved from Settings or
the CLI reach the portfolio and execution workers within about five seconds, without a restart
([ADR 0078](../decisions/0078-live-readiness-http-ack-venue-reload-definite-rejects.md)). The
market-data worker keeps the provider it started with until you restart it with
`docker compose restart market-data-worker`.

A key with View and Trade permissions is enough. Keys with more permissions are accepted, and
ThyTrader reports what it detects. Neither the key nor the permissions arm live trading. See
[Safety](safety.md) for what does.

Without credentials, live bots pause, and paper bots evaluate synthetic demo candles. The operator
`runtime` report then shows `DEMO_MARKET_DATA`.

## Day-to-day commands

```bash
make status   # service health (docker compose ps)
make logs     # follow API, worker and web logs
make down     # stop and remove the containers. Data volumes and .env are kept
make stop     # same as make down
```

`make down` and a plain `docker compose down` keep the database, market-data and credentials
volumes. Only `docker compose down -v` deletes them, and with them your history, datasets and
installation token. There is no undo.

## Settings that change without a restart

Non-secret settings live in `thytrader.yaml` at the repository root. Compose mounts that file into
the containers, and the browser's Settings page writes to it. That means saving Settings shows up
as a change in `git status`. Changes to YOLO, log level, worker intervals, market-data lookback,
the default ingest product and the notification provider apply without a restart. The bind
address, API port, environment and dataset location are read at startup only.

Secrets never go in `thytrader.yaml`. They stay in `.env` or the credentials volume.

## Portfolio snapshots

The portfolio worker records your Coinbase balances at startup and then every five minutes. Change
`snapshot_interval_seconds` in `thytrader.yaml` (60 seconds to 24 hours). **Refresh balances** on
Home re-reads Coinbase but does not add a history point.

Home's **Spot portfolio value** chart offers `1D`, `1W`, `1M` and `3M`. `3M` reads all history and
keeps the last 90 days. Long ranges are thinned to at most 300 representative points, and the chart
says so. Missed snapshots stay visible as gaps and are never filled in. The chart marks the cadence
as behind when the newest snapshot is more than two intervals old. Only live balances are
recorded, so demo mode draws no history.

## Market data

A separate market-data worker downloads Coinbase candles and publishes them as verified, immutable
Parquet datasets. It supports `1m`, `5m`, `15m`, `30m`, `1h`, `2h`, `4h`, `6h` and `1d`, the same
clocks strategies and bots can use. It only publishes complete, verified data and retries every
five minutes by default. Cadence, lookback and default product are set in `thytrader.yaml`. The
dataset location (`THYTRADER_MARKET_DATA_DATASET_ROOT`) is read at startup.

Only the market-data worker can write datasets. The API and research worker mount them read-only,
so a backtest reads exactly what the worker published.

To check ingestion or restart just that worker:

```bash
curl -sS "${THYTRADER_API_BASE_URL:-http://127.0.0.1:8200}/api/v1/market-data/ingestion?product_id=BTC-USD"
docker compose restart market-data-worker
docker compose logs --tail=100 market-data-worker
```

Restarts and retries are safe to repeat. A failed attempt stays visible until a later one
succeeds. Neither that endpoint nor Home starts a download. Use **Download data…** in a strategy's
Test stage or the `thytrader-data` CLI for that.

Old dataset revisions are cleaned up at worker startup and every six hours. The newest revision and
anything a stored backtest or bot references are always kept. Do not delete Parquet files or
manifests by hand. To preview or run a cleanup pass yourself:

```bash
docker compose exec market-data-worker /app/.venv/bin/thytrader-market-data-retention
docker compose exec market-data-worker /app/.venv/bin/thytrader-market-data-retention --confirm
```

The first command is a dry run. The second deletes.

Home's **Data health** section (closed by default, or open it at `/#data-health`) lists watched
datasets and includes **Data-source diagnostics**. Those check the connection and candle integrity
for one USD, USDC or USDT spot product. They are not a price chart, a signal or a sign that
trading is ready.

## Research workers

Backtests, studies and portfolio backtests run only in the research worker
([ADR 0092](../decisions/0092-research-worker-pool.md)). It never receives Coinbase credentials.
`THYTRADER_RESEARCH_WORKER_COUNT` in `.env` (default 2) sets how many jobs run at once. Each
process uses roughly 100 to 150 MB. If research jobs sit in `queued`, check that the
`research-worker` service is healthy. Operator health reports `RESEARCH_WORKER_MISSING` when it
is not.

## Running without Docker (development)

For backend or frontend development, use a separate checkout and database without live keys or
active deployments. You need Python 3.14, `uv` and Node `22.23.1` (`nvm use` reads `.nvmrc`).
If you bootstrapped this development checkout with `make run`, its `.env` already points at
PostgreSQL on port `5439`. Stop the competing development services before running them natively.

```bash
docker compose stop api worker market-data-worker execution-worker research-worker web
```

Then apply migrations and start each process in its own terminal.

```bash
uv sync
uv run alembic upgrade head
uv run thytrader-api
uv run thytrader-worker
uv run thytrader-market-data-worker
uv run thytrader-execution-worker
uv run thytrader-research-worker
cd web && npm ci && npm run dev -- --open
```

To use your own PostgreSQL instead, set `THYTRADER_DATABASE_URL` in `.env` first. Without a
database URL the research worker cannot claim jobs and history is not stored.

Native processes run in the `development` environment by default, where the installation token
is not enforced. They use the ignored `.thytrader-credentials/` folder instead of the Compose
volume. A native API reuses a token already there or creates one if the file is missing.
When switching back to Compose, [copy the Compose token](#using-the-clis-with-the-compose-stack)
if the host copy belongs to a different installation. See the [frontend guide](../../web/README.md)
and [contributor checks](../../AGENTS.md).
