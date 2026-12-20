# Stage F — Analytical market scenarios

`generate_scenarios(report, config)` returns exactly three records: bullish, bearish, and neutral/range. It uses one configured decision timeframe (default M15); it never substitutes another timeframe. Missing, invalid, insufficient, or stale decision-timeframe data makes all three scenarios UNAVAILABLE.

## Directional scenarios

A bullish/bearish scenario needs eligible multi-timeframe evidence on that side and a source-derived decision-timeframe entry reference. Candidates are confirmed, non-invalidated demand/supply zones and support/resistance levels positioned on the relevant side of the latest close. The selected entry is the closest such reference; a zone preserves its actual base range, while a price level remains a point. No quote or candle price is generated.

A scenario is TRIGGERED only when the decision timeframe has a matching confirmed BOS/CHoCH within `max_break_age_bars` and the combined report is not MIXED. Otherwise, an evidence-backed setup is WATCHLIST and states the close condition required for confirmation. Mixed evidence is retained in the supporting/conflicting evidence-id fields and prevents a triggered status.

Stop references come only from confirmed source boundaries: demand-zone low/support/lower confirmed swing low for bullish setups; supply-zone high/resistance/upper confirmed swing high for bearish setups. Targets come only from opposing confirmed levels/zones. Targets are sorted by proximity and limited by `max_targets`. Risk/reward is calculated only when entry, stop, and first target define strictly positive risk and reward from conservative entry-zone edges. Missing references remain `None` and are explained; no arbitrary ATR offsets or numerical targets are introduced.

Invalidation states the relevant source boundary; expiration states the maximum wait for a fresh structural break, stale-data cancellation, and source invalidation. A TRIGGERED label describes that the stated technical condition occurred; it is not an order or recommendation. No order is ever placed.

## Range scenario

A range watchlist is emitted only when the combined state is NEUTRAL and the decision timeframe has confirmed support below and confirmed resistance above the latest close. Its reference is the observed interval between those levels. It has no stop or risk/reward because it is not a trade plan. A closed-candle boundary break or a change from neutral state cancels the range premise.

## Limits

Scenarios are rule-based descriptions, not guaranteed predictions or calibrated probabilities. A trigger can occur without a complete stop/target set; in that case the missing references and absent risk/reward are explicit. Conflicting timeframes may still produce conditional watchlists, never a triggered combined directional scenario. All evidence is traceable to Stage E evidence ids and source timeframe/candle/level/zone timestamps.

Subsequent scenario outcomes (target first, invalidation first, unresolved, not entered, unavailable, insufficient references, range not evaluated), time-to-resolution and overlap flags are tracked separately by `analysis/scenario_quality.py`; see [validation and scenario quality](analysis-validation.md). Overlapping observations are not counted as independent, and failed or invalidated scenarios are retained rather than discarded.
