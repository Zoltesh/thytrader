# Execution costs and earned fee tiers

Use identical strategy, dataset, capital and dates for two runs. First submit a fixed-rate
case using `uv run thytrader-research submit-backtest --file fixed.json --confirm`.
Then add the optional fields below at the request root and submit the second file.
For clean attribution, keep execution stress the same across the two cases. Also vary it
separately to test sensitivity. These numbers are synthetic.

```json
{
  "maker_fee_rate": "0.004",
  "taker_fee_rate": "0.006",
  "fixed_slippage_bps": "5",
  "spread_bps": "10",
  "volume_fee_schedule": {
    "tiers": [
      {"minimum_volume": "10000", "maker_fee_rate": "0.003", "taker_fee_rate": "0.005"},
      {"minimum_volume": "30000", "maker_fee_rate": "0.002", "taker_fee_rate": "0.004"}
    ],
    "history": [{"age_seconds": 86400, "notional": "500"}]
  },
  "execution_stress": {
    "entry_latency_bars": 1,
    "maker_penetration_bps": "2",
    "entry_fill_fraction": "0.5",
    "max_entry_volume_fraction": "0.05"
  }
}
```

Use decimal strings and amounts in the quote currency. Supply 1–64 positive, strictly
increasing thresholds and non-increasing rates bounded at `0.1` with maker at most taker. The
first tier's maker and taker rates cannot exceed the base rates. Omit history
for a cold start. Otherwise supply up to 4,096 positive volume buckets aged 1–2,591,999
seconds at the evaluation start. These inputs become research records and can appear in
exports. Use synthetic scenarios for material you intend to share.

The base rates apply below the first threshold. At each close, remove volume at least
30 days old. Select the highest threshold reached before fills on that close. Record
actual filled entry, add and exit notionals. Every simultaneous decision sees the same
tier. Resting entries and resting take-profits retain their placement-time maker rate through a tier
change. A replacement entry takes the rate active at the replacement close.
The terminal sale or cover uses the rate after the final close. A benchmark starts
with the same history and earns its own turnover. The model assumes all simulated
spot turnover qualifies and has no outside trades, balance benefits or venue update lag.

`entry_latency_bars` delays activation after placement and replacement. Only a traded
candle can fill a resting maker. Penetration applies to entries and targets. An entry
fills once at the smaller of the fraction of order size and the specified share of
bar volume. This cap applies per order. No queue or shared liquidity is reconstructed.
The volume cap and fee ladder apply only to spot and are rejected on futures runs. On futures
runs, `entry_fill_fraction` floors to whole contracts and refuses fills below one contract as
`entries_refused_at_fill`.

Read `diagnostics.fee_tier_bars` as counts of evaluation closes, base first then tiers in
ascending order, excluding the terminal `evaluation_end` quote. `no_trade_entries_waited` counts
active entry waits on quiet bars after any `entry_latency_bars` delay and is omitted when zero.
Inspect net return, drawdown, fees and trade count as well. Each study window starts
with its own copy of history. A portfolio can share qualification across sleeves using
[account replay](../../thytrader-portfolio/references/account-replay.md).

## Check a futures target

`uv run thytrader-research economics --file economics.json` sends a read-only
`POST /api/v1/research/economics`. For a synthetic contract use this complete input.

```json
{
  "side": "long", "entry_price": "10000", "quantity": "0.01",
  "stop_price": "9900", "target_price": "10040",
  "maker_fee_rate": "0.0002", "taker_fee_rate": "0.0005",
  "contract_size": "0.01", "fee_per_contract": "0.25"
}
```

One contract earns 0.40 gross and pays 0.54008 total at a maker target. The net
target is −0.14008 quote units. A non-gap stop uses its executable bid or ask with
adverse slippage. Spread can change when the trigger is reached. This check omits
funding, gaps and liquidation. A futures backtest gets contract size from its bound
instrument and uses `futures.fee_per_contract`.

## Spot venue minimums

Read `uv run thytrader-operator products` and record the observation time separately.
Copy only the six fields below for each traded spot product. Set the following object
as `execution_stress` or use it as the contents of `--execution-stress-file` where
supported. The example uses synthetic sizes.

```json
{
  "spot_product_rules": [
    {
      "product_id": "BTC-USD",
      "price_increment": "0.01",
      "base_increment": "0.0001",
      "quote_increment": "0.01",
      "base_min_size": "0.0001",
      "quote_min_size": "1"
    }
  ]
}
```

Supply 1–64 unique rows in ascending `product_id` order. Use positive decimal strings
with up to 18 digits on either side of the point and no exponent. Include all traded
products across studies or sleeves. Reference-only series need no row. A missing
traded product fails simulation. Futures reject this input.

Every row enters the fingerprint. Verify `fixed_spot_product_rules` on the result.
The model applies the snapshot to the entire window. Record the risk of using today's
rules on historical data. Omitting the field keeps continuous spot sizing.

An entry must cover the strategy floor and the venue minima after lot rounding.
Half the quantity rounded down to lots (at least one lot) must also meet venue minima
at the lowest entry, stop, buffered protective limit or target. Look for
`exit_below_venue_minimum` in entry skips. A partial rounded down to zero lots is a
refused fill. If a gap or smaller partial leaves an actual exit below the pinned
minimum, the run fails. Retain that failure in the comparison.
