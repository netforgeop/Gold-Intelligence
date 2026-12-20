# Validation, causality audit, scenario quality and data integrity

This document covers the Phase 2 quantitative audit and the new non-execution validation tools: `validate`/walk-forward windows, cost sensitivity, scenario quality tracking and candle data-quality inspection. All tools are deterministic and read-only. None place or modify orders. None claim profitability or statistical significance.

## 1. Lookahead and data-leakage audit

All analysis stages accept normalized UTC candles and use an explicit `as_of` cutoff. A candle is closed only when `timestamp + timeframe duration <= as_of`; open, incomplete and future candles are excluded before calculation.

| Stage | Causal rule | Availability timestamp |
|---|---|---|
| EMA, RSI, ATR (`analysis/indicators.py`) | Sequential recurrence from earlier closed values only. Appending future candles cannot change earlier values. | Each value aligns with its closed candle. |
| Swings (`analysis/structure.py`) | Pivot at index `i` needs `left_bars` closed bars before and `right_bars` closed bars after. Potential tail pivots have no classification, confirmation timestamp, bias or break vote. Ties in a full window are excluded. | `confirmed_at` is the close of candle `i + right_bars`, not the pivot timestamp. |
| BOS/CHoCH (`analysis/structure.py`) | Close-cross scan over closed candles. A level confirmed at a candle's close becomes eligible only on a later candle. Each confirmed level breaks at most once. Wicks alone do not count. | `confirmed_at` is the break candle close. |
| Support/resistance (`analysis/levels.py`) | Only confirmed swing reactions with a complete `reaction_bars` closed window and warmed-up ATR at the pivot. Clusters are built in evidence-availability order; a later touch cannot rewrite an earlier cutoff result. | `creation_timestamp`/`last_confirmation_timestamp` and every `LevelTouch.reaction_confirmed_at` come from closed reaction-window boundaries. |
| Supply/demand (`analysis/zones.py`) | Compact base uses closed bars and ATR at the base end. A zone confirms only when a closed departure candle first closes beyond the base with sufficient ATR displacement. Retests/invalidation scan only closed candles after departure. Developing bases are separate records with `confirmation_timestamp=None` and are never asserted as confirmed. | `confirmation_timestamp` is the qualifying departure candle close; `invalidated_at` is the invalidating candle close. |
| Multi-timeframe (`analysis/multi_timeframe.py`) | Each timeframe is filtered independently by the same `as_of`; missing/stale/invalid/conflicting data are preserved and never substituted or resampled. Evidence carries `available_at` from the confirming component. | Every evidence item satisfies `available_at <= as_of`. |
| Scenarios (`analysis/scenarios.py`) | Uses only the point-in-time multi-timeframe report for the configured decision timeframe. Entry/stop/target references come from detected levels, confirmed zones, confirmed swings or observed range bounds. No extrapolated prices. | Every reference satisfies `source_timestamp <= available_at <= analysis_timestamp`. |
| Historical evaluation (`analysis/backtest.py`, `validation.py`) | At each closed decision bar, re-runs point-in-time analysis at that bar close. Signals before the window/out-of-sample start are development context only and never scored. Simulations observe only later bars to resolve entry/stop/target/time limit. | Decisions use data closed at the decision bar; outcome resolution uses only bars after the decision bar. |

Deterministic regressions are in `tests/test_analysis_lookahead_audit.py` and the indicator/structure/levels/zones/scenario tests. They include: exact right-window swing close boundary, zone departure-close boundary, fixed-`as_of` prefix equality when future bars are appended across every stage, all timestamp invariants, scenario reference availability, EMA/RSI/ATR future independence, open-candle exclusion from backtest decisions, and simulation invariance to candles after the exit bar. Any future leak in these paths would change an earlier decision/result and fail these tests.

## 2. Multi-window walk-forward evaluation

`analysis.validation` provides:

- `WalkForwardConfig` — single clear configuration for fixed rules, costs, position sizing, `warmup_bars`, `in_sample_fraction`, `oos_windows`, and minimum sample.
- `evaluate_timeframe_windows(...)` — splits one closed decision-timeframe stream into:
  1. `warmup_bars` closed bars used only as context (never scored),
  2. one `IN_SAMPLE` segment of the remaining bars (`in_sample_fraction`),
  3. up to `oos_windows` contiguous, non-overlapping `OUT_OF_SAMPLE` segments covering the rest.
- `walk_forward_windows(...)` — evaluates each configured decision timeframe separately and returns results grouped by timeframe.
- `WalkForwardResult` — keeps the in-sample window separate from the OOS windows, aggregates OOS metrics across windows, and returns OOS metrics by market regime.

Every window is evaluated with `out_of_sample_start` equal to the first bar close inside that window and `as_of` equal to the last bar close inside that window. Only candles closed at the window end are passed to the window evaluation. Earlier bars are context/warm-up. A trade still open at a window end exits at that window's final close and is labeled `evaluation_end`; it is not silently treated as a completed target/stop win. No parameter is fitted or selected on any window. Earlier OOS bars become available as context for later OOS windows (expanding walk-forward), but performance is scored only inside each window and never duplicated across windows.

Market regime is a causal label per closed decision bar using EMA20/EMA50 computed from closed bars: `TRENDING_UP` (close > EMA50 and EMA20 > EMA50), `TRENDING_DOWN` (close < EMA50 and EMA20 < EMA50), `RANGE` otherwise, and `UNKNOWN` during warm-up. It is descriptive grouping, not a regime forecast.

Reports include trade count, win rate, expectancy, profit factor, maximum drawdown, average planned R:R, average R multiple, gross/net P&L, commissions, spread/slippage costs, by-timeframe metrics, by-regime metrics, and explicit insufficient-sample warnings. If there is not enough closed history, the result contains explicit warnings and no fabricated windows or metrics.

## 3. Cost sensitivity analysis

`sensitivity_analysis(...)` runs the same fixed rules and the same OOS boundary/date range one factor at a time:

- base assumption point,
- each supplied spread value (others at base),
- each supplied slippage value (others at base),
- each supplied commission value (others at base).

Only the named cost changes; spread must remain strictly positive, while slippage and commission must be non-negative. This is a descriptive robustness table, not cost optimization, return prediction, or a statistical significance test. Higher costs cannot be assumed to improve results; trades can change outcome between stop/target because fill prices move.

## 4. Scenario quality tracking

`analysis.scenario_quality.track_scenarios(...)` generates scenarios at each closed decision bar from point-in-time data, then tracks each generated scenario's later outcome using subsequent closed candles. It records **every** generated scenario, including:

- `TARGET_FIRST` — first target reference touched after entry.
- `INVALIDATION_FIRST` — stop/invalidation reference touched first.
- `UNRESOLVED` — entry touched but neither target nor invalidation touched within the tracking horizon (or data ended first).
- `NOT_ENTERED` — entry reference was not touched within `entry_wait_bars` (or data ended first).
- `UNAVAILABLE` — scenario engine marked the scenario unavailable.
- `INSUFFICIENT_REFERENCES` — directional scenario lacks entry, stop or target references.
- `RANGE_NOT_EVALUATED` — range watchlist has no directional stop/target rule under the current scenario definition.

Resolution rules mirror the conservative backtest price logic without costs: OHLC is treated as BID-based price levels; the first entry touch is detected by candle-range intersection; stop/invalidation is checked before target on every bar including the entry bar; a target-only touch on the entry bar is ignored because intrabar order is unknown. `resolution_timestamp` is the close time of the resolution candle. `bars_to_resolution` is the decision-timeframe bar index distance from the decision bar to the resolution bar.

Overlapping scenarios are not counted as independent observations. Each record has an active interval from its decision bar to resolution/horizon end. A record whose active interval overlaps any earlier record's active interval is flagged `overlapping_earlier=True` and assigned an overlap group. All records remain in `records`; the report exposes both all-scenario outcome counts and independent-record counts (`independent_count`, `independent_outcome_counts`), plus overlapping count, time-to-resolution statistics and insufficient independent resolved sample warnings. Failed, invalidated, not-entered and unavailable scenarios are never silently discarded. Range scenarios are recorded but excluded from directional target-vs-invalidation rates.

## 5. Candle data integrity

`analysis.data_quality.inspect_candle_data(...)` is a read-only check. It reports:

- symbol/timeframe/provider identity mismatches,
- OHLC and volume integrity defects,
- duplicate timestamps,
- out-of-order timestamps,
- timestamp gaps with previous/next timestamps, missing seconds and missing bars,
- closed candles at `as_of`, incomplete started candles, and future-starting candles,
- warnings and an `ok` flag (false for structural/identity defects; calendar gaps and incomplete/future candles are reported separately and never filled).

Gaps are reported, not interpolated. Weekend/session gaps can be normal for XAUUSD. Analysis modules continue to exclude incomplete/future candles via the same `as_of` close-time rule; developing supply/demand zones are explicitly labeled unconfirmed. SQLite persistence and MT5 read-only behavior are unchanged.

## 6. Known failure modes and limitations

- OHLC bars do not reveal intrabar path. When stop and target are both inside one candle, conservative stop-first handling is used; a lower-timeframe intrabar replay is not implemented. A stop gapped through by the opening price fills at the worse open (bid-based), which can exceed the planned risk.
- Fixed spread/slippage/commission assumptions are user-provided constants; they do not model time-varying spread, liquidity, volatility-dependent slippage, partial fills, financing/swap or broker execution rules. No leverage, margin cap or lot-size rounding is modeled; fractional units are allowed.
- Dashboard backtesting remains limited to the selected decision timeframe, last 120 closed OOS bars, zero commission and zero slippage by default in the UI, with the latest broker tick spread. The adapter/config API supports commission, slippage and risk sizing, but the dashboard does not expose input controls for them.
- Scenario quality uses fixed entry-wait and holding horizons and first target only. A scenario can resolve differently under another horizon. Overlapping scenario windows are flagged, but the independent count can still be small; no statistical significance is claimed.
- Source-derived planned R:R can be very large when the reference stop is close to the entry reference. Simulated planned risk per unit includes spread, slippage and round-trip commission, so actual R multiples can differ materially from the source-reference planned R:R.
- Account-unit P&L can differ in sign from price-unit P&L across a group of trades when per-trade risk sizing gives different position sizes to wins and losses; equity is held fixed and not compounded.
- All rules are mechanical OHLC definitions. Results depend on history coverage, gaps, parameters and sample size. No profitability or predictive-accuracy claim is made.
