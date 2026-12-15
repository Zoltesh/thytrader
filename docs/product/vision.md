# Product vision

ThyTrader gives a trader one place to answer three questions. Which rules produced a trade?
Would it still make sense after costs? What authority does the running strategy have over funds?

The workstation runs on the operator’s machine. A person can use the browser, work from the
command line or grant an agent a specific task. The [operator skills](../../skills/README.md)
are the primary interface for agents. The browser remains a complete working environment for
human research and everyday spot trading. Some advanced features, including live futures starts,
require the CLI or HTTP API. See [ADR 0030](../decisions/0030-agent-e2e-primary-surface.md)
and [ADR 0031](../decisions/0031-coinbase-first-platform-end-state.md).

## What should stay true

1. **Preserve the evidence.** Save strategies as editable documents. Freeze their exact rules
   when starting research or a deployment. Keep the history of stopped paper and live bots
   when their strategy is deleted.
2. **Show the assumptions.** Name the dataset, fees, fill rules and limits of each simulation.
   Distinguish missing data from a verified interval with no trades. Keep unknown values visible.
3. **Separate research from authority.** A backtest can explain a signal. It cannot place a
   venue order. Paper and live books add risk checks that a [simulation](../architecture/backtest-simulation.md)
   cannot fully reproduce. A paper result never arms live trading.
4. **Make intervention possible.** Show the orders, fills, protection and last decision for a
   running bot. Prefer maker orders for entries while allowing risk-reducing exits to take liquidity.
5. **Respect the installation boundary.** Keep exchange credentials on the server and default
   to loopback access. Document what an optional external model or notification service receives.
6. **Give agents bounded tasks.** Keep diagnostics read-only. Make every mutation and exception
   to confirmation discoverable in the relevant skill. Give discretionary
   [agent desks](../../skills/thytrader-desk/SKILL.md) a mandate, a budget and explicit limits.
   Live acknowledgement always remains separate.

## Scope

ThyTrader supports Coinbase Advanced Trade spot and standalone CFM futures strategies.
A live futures book is limited to eligible perpetual-style contracts. It needs a separate
capital allocation, policy approval and both [live acknowledgements](../user/safety.md#confirmation-and-live-arming).
A live spot short uses inventory already held. Futures have their own margin and liquidation rules.

Current scope excludes public multi-tenant hosting, other exchanges, high-frequency execution,
exchange queue simulation, futures portfolio sleeves and live dated-contract expiry handling.
[Architecture](../architecture/overview.md) describes the implementation. The [decision log](../decisions/README.md)
records how that scope evolved.
