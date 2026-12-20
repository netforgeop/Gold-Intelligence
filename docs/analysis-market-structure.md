# Stage C — Market structure rules

## Input contract and closed candles

`analyze_structure(candles, as_of=...)` accepts ordered, normalized `Candle` values and requires a timezone-aware analysis time. Inputs must have one symbol, timeframe, and provider, and strictly increasing timestamps. A candle is closed and eligible only when `timestamp + timeframe.seconds <= as_of` (both interpreted in UTC). An open/future candle is excluded. Returned source times and candle indices retain identity to the original input sequence.

## Swings

Default left/right widths are two closed candles. A candidate at index `i` is a confirmed swing high only if its high is strictly greater than every high in the two left and two right bars. A swing low requires its low to be strictly less than all corresponding lows. The pivot becomes confirmed at the close boundary of the final required right bar (`i + right_bars`); its `candle_timestamp` identifies the pivot and `confirmed_at` records when it became knowable. Only confirmed pivots can classify structure or provide break levels.

A tail candidate is POTENTIAL when it has the full left side, has fewer than the required right-side closed bars, and is a strict extremum against all currently available neighbors. It carries no HH/HL/LH/LL classification and no confirmation timestamp. It is excluded from all bias and break calculations. Potential candidates can disappear or become confirmed as later data arrives; they are never retroactively considered confirmed before their `confirmed_at`.

Ties inside a complete pivot window are not assigned to either candle; they generate an ambiguity warning. This prevents arbitrary selection from a flat/double top or bottom. `equality_tolerance` applies when classifying successive already-confirmed swings, not to pivot selection; default is exact equality (`0.0`).

## Classification

Confirmed highs are compared only to the immediately preceding confirmed high: higher by more than tolerance = HH; lower by more than tolerance = LH; otherwise EQH. Confirmed lows are compared only to the preceding confirmed low: higher = HL; lower = LL; otherwise EQL. The first pivot of each kind is `SWING_HIGH` or `SWING_LOW`. Potential pivots are unclassified.

## BOS and CHoCH

At each closed candle, only the latest previously confirmed high and low levels are eligible. A level confirmed at the current candle close becomes eligible starting with a later candle. An upward break requires the previous close to be at or below the eligible swing-high level and the current close to be strictly above it. A downward break requires previous close at or above the eligible swing-low level and current close strictly below it. Wicks alone never break structure. Each confirmed pivot level can produce at most one break event; older levels are not reactivated after a newer pivot is confirmed.

An upward break is CHoCH only when the established bias is BEARISH; otherwise it is BOS (including the first break from NEUTRAL). A downward break is CHoCH only from BULLISH; otherwise it is BOS. A confirmed event updates bias to its direction. Break events carry the break candle/index/close time, source identity, broken level and pivot timestamp, direction, classification, and prior bias. Potential BOS/CHoCH events are deliberately not produced: a close-cross can only be confirmed after the candle has closed.

If the same close somehow satisfies both directional break conditions (for example, inconsistent/overlapping levels), neither direction is silently preferred; the analysis retains its prior bias and reports a conflict warning.

## Warm-up and interpretation

No swing can be confirmed until at least `left_bars + 1 + right_bars` closed candles exist. Less history yields no fabricated pivots, neutral bias absent breaks, and a warning. If left-side bars exist but right-side confirmation is incomplete, a qualifying tail extreme may be included in `potential_swings`. BOS/CHoCH describe mechanical OHLC close crossings only; they are not trade signals or claims about participant intent.

All output is deterministic for the same input prefix and `as_of`. Later candles cannot alter results at a fixed earlier analysis time. Future inputs are filtered before pivot and break processing.
