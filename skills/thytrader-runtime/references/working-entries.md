# Working entry checks

When a summary shows `open_unverified`, inspect `book_totals.working_orders` and
`show UUID --detail full`. A flat phase with an outstanding order cannot certify a
settled book. A missing summary ledger can also mean a history exceeded the replay
limit. Never convert a missing trade count into zero.

On expiry the worker cancels the original limit and reconciles any late fills. A
replacement uses the current maker price rounded to the product increment, the latest
ATR and the smaller of the new size and the unfilled remainder. The worker rechecks
minimums and risk before submission. A partial position keeps its stop and target.
A refused replacement cannot increase inventory. Check the decision journal and current
position before interpreting cancellation as a flat book.

All markets in one spot strategy share its exposure budget. Open inventory at cost
and working entry remainders count, including sibling markets and pyramid adds.
A working take-profit puts a paper book in pending exit and blocks adds. A no-target
position may add if the strategy and risk policy permit it. A close cancels pending adds.

A flat zero-volume paper candle advances the clock without matching resting limits.
A following traded bar can fill a still-active order. The venue determines live fills.
For futures, the target guard includes fixed fees on entry and exit. Compare with
`thytrader-research economics --file economics.json` using the same contract size,
quantity in base units, rate fees and per-contract fee.
