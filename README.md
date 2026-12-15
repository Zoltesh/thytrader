![ThyTrader](docs/assets/thytrader.webp)

**ThyTrader is a self-hosted trading workstation for Coinbase.** Backtest a strategy, run it
on paper and inspect why it took a trade or passed. You can use the browser, the CLI or an
authorized agent.

[Quickstart](#quickstart) · [Tour](docs/user/operate.md) · [Research](docs/user/research.md) · [Safety](docs/user/safety.md) · [Agents](skills/README.md)

![ThyTrader Home with a one-day portfolio chart and three paper strategies, using synthetic data](docs/assets/workstation.png)

*The Home screen with a simulated Coinbase connection, sample balances and three paper bots.*

## Quickstart

You need Git, [Docker with Compose v2](https://docs.docker.com/compose/), [uv](https://docs.astral.sh/uv/)
and Make. A fresh install opens with demo balances. No Coinbase key or AI provider is required.

```bash
git clone https://github.com/Zoltesh/thytrader.git
cd thytrader
make run
```

Open **[ThyTrader on localhost](http://127.0.0.1:5175)**. In **Strategies**, pick a template
and open **Build** to inspect its entry and exit rules. Without Coinbase credentials, paper bots
use synthetic candles. For historical research, [prepare a verified dataset](docs/user/setup.md#market-data)
before opening **Test**.

Use `make status` to check the services and `make down` to stop them while keeping your data.
The [setup guide](docs/user/setup.md) covers ports, credentials and running without Make.

## One strategy, three ways to run it

Each run records its own copy of the rules. Editing a strategy leaves earlier results and
running bots unchanged. Only an explicitly authorized live bot sends strategy orders to Coinbase.

![Backtests use historical candles. Paper bots simulate orders. Live bots trade real funds.](docs/assets/strategy-runs.svg)

## Would the strategy still work after fees?

A backtest at a discounted fee rate assumes you already qualify. To test what it costs to reach
and keep a tier, run the same rules and dates with a [rolling 30-day fee schedule](skills/thytrader-research/references/execution-costs.md).
Qualifying spot fills build volume, old fills age out, and resting maker orders keep the rate
they had when placed.

- **Test the assumptions.** Compare net returns and drawdowns under wider spreads, slower
  entries or partial fills. Reserve unseen dates for a [walk-forward study](docs/architecture/research-studies.md).
- **Combine strategies.** [Replay a portfolio](skills/thytrader-portfolio/references/account-replay.md)
  with shared volume, exposure limits and loss breakers. See which orders would have been refused.
- **Investigate a trade.** Open **Why** to see which conditions matched on a candle, whether
  the bot placed an order and what blocked a skipped entry.

A candle can’t tell you where an order sat in the queue. [The simulator](docs/architecture/backtest-simulation.md)
documents fill assumptions and the account checks that apply only to running bots.

## Run it your way

The browser and agent tools share a local API. These read-only commands check the running
services and show the simulator’s assumptions. Run them from the repository root.

```bash
uv run thytrader-operator health
uv run thytrader-research backtest-model
```

Before making changes from the CLI, [configure the installation token](docs/user/setup.md#using-the-clis-with-the-compose-stack).
Open [`ops/`](ops/README.md) for agent workflows. The [eight skills](skills/README.md) separate
diagnostics, research and trading permissions. You can also [replay captured evidence offline](skills/thytrader-runtime/references/live-execution-replay.md#credential-free-synthetic-example)
without an account or a running stack.

**Live trading places real orders.** It requires separate authorization and a risk policy.
The browser can start live spot strategies. Live futures support is limited to standalone
Coinbase Financial Markets (CFM) perpetual-style contracts. Those starts require both live
acknowledgements through the CLI or API. Read the [safety guide](docs/user/safety.md)
before enabling trading.

---

[Product vision](docs/product/vision.md) · [Architecture](docs/architecture/overview.md) · [Decision log](docs/decisions/README.md) · [Contributor guide](AGENTS.md)
