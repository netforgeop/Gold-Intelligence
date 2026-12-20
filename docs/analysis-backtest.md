# Stage G — Walk-forward historical validation

`walk_forward_validate(candles_by_timeframe, symbol=..., as_of=..., config=...)` re-runs the Stage E point-in-time analysis and Stage F scenario engine at each closed decision-timeframe bar. Only signal closes at/after the explicit UTC `out_of_sample_start` are scored. Earlier candles may warm indicators but are never counted as evaluation trades. Rules are fixed; no fitting or parameter optimization is performed on the OOS period. Each configured decision timeframe is tested independently; cross-timeframe hypothetical outcomes can overlap and are not a combined portfolio.

A simulated trade requires a TRIGGERED directional scenario with source-derived entry, stop, target, and planned risk/reward references. It waits up to `entry_wait_bars` for a future candle range to intersect the entry zone; no fill is assumed if price never returns. Entry uses the conservative source boundary. Evaluation then observes only later bars up to `max_holding_bars` or the supplied `as_of`; no future data is used to create the scenario. On a candle touching both stop and target, stop is assumed first. A target-only touch on the same candle as entry is ignored because OHLC cannot establish whether it preceded the fill; a stop touch on that bar is conservatively counted as a stop.

## Explicit cost assumptions

A positive fixed `spread_price_units` input is mandatory; there is no implicit zero-spread default. OHLC is treated as BID-based: long entry crosses to ask (adds spread), short exit crosses to ask. `transaction_cost_per_unit_per_side` is an explicit configurable assumption. Position size is one unit and no slippage, financing, commissions beyond the configured cost, or broker execution rules are inferred. These are simulated price-unit outcomes, not actual account returns.

## Metrics

The report contains total trades, wins/losses/breakeven, win rate, profit factor (None when there are no losing trades), mean net expectancy in price units, maximum peak-to-trough drawdown in price units, average **planned** risk/reward from source references, maximum consecutive losses, net P&L, long/short statistics, and per-timeframe metrics. A configurable minimum sample warning is shown; the engine makes no profitability or predictive-accuracy claim. No eligible trade outcomes yields explicit warnings rather than fabricated metrics.

The report records OOS start, first available development timestamp, spread/cost assumptions, signal bars evaluated, skipped candidates, evidence ids for each hypothetical outcome, and each simulated entry/exit timestamp. Inputs are validated for symbol/timeframe/provider consistency and strict chronological order on each decision stream. Prefix tests hold `as_of` fixed while future bars are appended and assert identical validation output.
