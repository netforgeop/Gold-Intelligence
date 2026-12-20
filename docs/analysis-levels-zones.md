# Stage D — Support/resistance and supply/demand rules

## Shared data contract

Both detectors accept normalized, strictly chronological candles with one symbol, timeframe, and provider. `as_of` must be timezone-aware and is normalized to UTC. Only candles satisfying `candle.timestamp + timeframe duration <= as_of` participate. Outputs retain source identity and timestamps; absent evidence yields no result, not an estimated price.

## Support and resistance (`detect_support_resistance`)

1. Candidate touches are only Stage C **confirmed** swing lows (support) and highs (resistance). Potential swings never count.
2. Each touch must have a full configured `reaction_bars` of later closed candles. A partial/recent reaction window is omitted. ATR at the pivot must be warmed up and positive.
3. Favorable excursion is `max(future highs) - swing-low` for support, or `swing-high - min(future lows)` for resistance. Reaction quality is excursion divided by ATR at the pivot. A touch qualifies at or above `min_reaction_atr`.
4. Touches are processed by the time their evidence is available: the later of swing confirmation and reaction-window close. Each price is assigned to at most one nearest cluster within `price_tolerance`; clusters cannot grow beyond `2 * price_tolerance` span, preventing unbounded chain-merging. A cluster below `min_touches` is omitted. With zero tolerance, only exactly matching prices cluster.
5. Level price is the arithmetic mean of member pivot prices. The score is 0–100:

   `100 * (touch_weight * min(touch_count / touch_strength_scale, 1) + (1-touch_weight) * min(mean_reaction_atr / reaction_strength_scale, 1))`

   The formula inputs and every supporting touch are returned. Creation time is when the first clustered touch's full evidence became available; last-confirmation time is the latest member touch's evidence-availability time.

Defaults: price tolerance 1.0 instrument price units, two touches, three reaction bars, ATR 14, minimum reaction 0.5 ATR, touch scale 4, reaction scale 2, touch weight 0.6, and 2/2 swing confirmation. All thresholds are configurable. Levels with insufficient ATR or reaction history are explicitly warned/omitted.

## Supply and demand (`detect_supply_demand`)

A base is a configurable contiguous run of closed candles. Every candle must have body/range ratio at or below `max_body_ratio`; the full combined base range (maximum high minus minimum low) must be at or below `max_base_range_atr * ATR` at the last base candle. A zero-range candle has body ratio zero; ATR still must be warmed up and positive. Zone boundaries are the complete base low/high range.

Within the next `departure_window` closed candles, the first candle that qualifies confirms a zone:

- Demand: bullish candle (`close > open`), close strictly above base high, and `(close - base high) / base ATR >= min_departure_atr`.
- Supply: bearish candle (`close < open`), close strictly below base low, and `(base low - close) / base ATR >= min_departure_atr`.

Confirmation/creation timestamp is the departure candle's close time. The record explains base range/body tests, departure direction, ATR multiple, and configured window. Scanning consumes the base-through-departure span, avoiding repeated detection of the same base/departure sequence.

If fewer than `departure_window` later closed candles are available, a compact base is returned separately as DEVELOPING, not as confirmed supply/demand. Direction is suggested only when observed partial close displacements are exclusively on one side; a developing direction is not a confirmed zone. If both directions have partial evidence, direction is unset. An expired base without a qualifying departure is omitted.

After confirmation, each later candle whose range intersects the zone counts as one retest. `tested_retests` and `mitigated_retests` are configurable thresholds (defaults one and two): fewer than the tested threshold = FRESH, at least tested but below mitigated = TESTED, and at/above mitigated = MITIGATED. Invalidation is checked first: demand invalidates on a close strictly below the zone low; supply on a close strictly above the zone high. Invalidated zones remain in confirmed output with INVALIDATED freshness and the invalidation close timestamp. The invalidation candle itself is not counted as a retest.

Defaults: one base candle, ATR 14, maximum body/range 0.35, maximum base range 0.8 ATR, three departure bars, and minimum departure 1.5 ATR. All thresholds are configurable.

## Interpretation limits

These are reproducible OHLC price-pattern definitions. No inference about institutional orders, banks, hidden liquidity, or market participants is made. A developing base is explicitly unconfirmed. No levels/zones are predictions or order instructions. Results depend on available historical coverage and the configured parameters.
