# Stage E — Multi-timeframe analysis

## API and independence

`analyze_multi_timeframe(candles_by_timeframe, symbol=..., as_of=..., config=...)` is a pure orchestration function in `analysis/multi_timeframe.py`. It calls the existing EMA/RSI/ATR, structure, level, and zone APIs separately for each requested timeframe. It has no UI, MT5 connection, AI, network, or execution dependency. It returns a `MultiTimeframeReport` containing one `TimeframeAnalysis` for every expected timeframe, including explicit entries for missing/invalid/insufficient streams.

Each stream must use normalized candles for the requested symbol/timeframe and one provider, be strictly chronological, and contain no duplicates. Mixed streams are marked INVALID for that timeframe. Provider mismatch across otherwise valid timeframes preserves each local result but suppresses combined scoring and marks a source conflict. Unrequested inputs are warned about rather than substituted.

## Close-time alignment and freshness

Candle timestamps are UTC bar-open times. A candle is used only if `timestamp + timeframe.seconds <= as_of`. This same explicit UTC cut is passed to every analysis component. No unfinished candle is included; no timeframe is resampled, interpolated, or used as a substitute for another. The report retains both each candle's open timestamp and its close-availability time, plus the first/latest eligible candle and latest close.

Data freshness is only a recency label, not a live-market status. The latest eligible candle's age is compared to `timeframe.seconds * stale_after_periods` (default three periods). STALE timeframe outputs remain fully visible but their evidence is explicitly marked ineligible for the active confluence score. Missing and stale timeframe lists are part of the summary. A stream with no candle closed by `as_of` is INSUFFICIENT; invalid inputs are INVALID; indicator or history warm-up produces PARTIAL. Absence of a qualifying level/zone by itself does not make otherwise complete data partial.

## Per-timeframe calculations

Each timeframe retains raw EMA values, RSI, ATR, Stage C structure, Stage D levels, and Stage D zones. EMA stack is tested in descending period order: bullish alignment requires EMA200 < EMA100 < EMA50 < EMA20; bearish is the strict reverse. Trend additionally requires last close on the corresponding side of EMA20. A stack/close disagreement is represented as conflicting evidence, not silently netted. RSI above the positive threshold (default 55) is positive momentum, below the negative threshold (default 45) negative, and between/inclusive thresholds neutral. Unwarmed values remain `None` and produce warnings.

## Evidence ledger and confluence

Every directional evidence item has an id, timeframe, component, direction, source candle timestamp, availability time, description, reference value, and a boolean indicating whether it contributes to the current score (with an exclusion reason when it does not). Confirmed structure swings are retained as non-voting audit evidence; the latest confirmed BOS/CHoCH is the active structure vote. The nearest configured ATR-proximity support and nearest resistance can each contribute one vote per timeframe; likewise the nearest non-invalidated demand and nearest supply zone can each contribute one vote. This preserves nearby opposing evidence without allowing many clustered records of one type to multiply votes. Their full level/zone records and original source touches/departure remain attached to the per-timeframe report.

Default timeframe weights are D1/H4 = 3, H1/M30/M15 = 2, M5/M1 = 1; overrides are configurable. Each active directional component vote receives its timeframe's weight. The score is `(bullish_weight - bearish_weight) / (bullish_weight + bearish_weight)`, or unavailable with no directional evidence. This is a signed evidence balance, not a probability. Raw weights, opposing evidence pairs, neutral/stale/missing timeframes, and source conflicts are returned alongside it. If both active bullish and bearish evidence exist, state is MIXED and direction is CONFLICTED regardless of score. If valid sources differ, the cross-provider score is withheld entirely. No confluence is presented as proof of future movement.

## Deterministic behavior and edge cases

The same input and `as_of` produce equal reports. Inputs after the `as_of` close boundary cannot affect indicators, structure, levels, zones, or evidence. Tests cover fixed-time prefixes, exact close boundaries, missing/invalid/stale/partial streams, cross-timeframe disagreement, source mismatch, and evidence availability timestamps. This layer does not infer live connectivity from candles and makes no prediction/profit claim.
