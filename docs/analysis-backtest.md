# Stage G — Walk-forward historical validation

`walk_forward_validate(candles_by_timeframe, symbol=..., as_of=..., config=...)` re-runs Stage E point-in-time analysis and Stage F scenario generation at each closed decision-timeframe bar. Only signal closes at/after the explicit UTC `out_of_sample_start` are scored. Earlier candles may warm indicators but are never counted as evaluation trades. Scenario/structure rules are fixed; no fitting or parameter optimization is performed on the evaluation period. Each configured decision timeframe is tested independently; cross-timeframe hypothetical outcomes can overlap and are not a combined portfolio.

Multi-window in-sample/out-of-sample evaluation, sensitivity analysis, scenario quality tracking and data-integrity checks are described in [validation and data quality](analysis-validation.md).

## Signal and fill rules

A simulated trade requires a TRIGGERED directional scenario with source-derived entry, stop, target, and planned risk/reward references from the point-in-time analysis at that closed decision bar. It waits up to `entry_wait_bars` for a later candle range to intersect the entry reference; no fill is assumed if price never returns. Entry uses the conservative source boundary. Only later candles up to `max_holding_bars` or the supplied `as_of` are observed; no future candle creates the scenario.

OHLC bars are treated as **BID-based**:

- Long entry crosses to ASK: `entry_high_bid + spread + slippage`. Long exits sell at BID: target/stop bid level (or worse gap open) minus slippage; expiry exits at final close minus slippage.
- Short entry sells at BID: `entry_low_bid - slippage`. Short exits buy at ASK: target/stop bid level (or worse gap open) plus spread plus slippage; expiry exits at final close plus spread plus slippage.

Spread is therefore paid once per round trip on the buy side, and slippage is adverse on every entry and exit fill. Entry/exit prices stored in trades are actual simulated fill prices under these conventions.

Same-candle ambiguity is handled conservatively:

- If stop/invalidation and target are both touched within one OHLC candle, stop is assumed first.
- A stop touch on the entry candle is counted as a stop; a target-only touch on the entry candle is ignored because OHLC cannot establish whether the target happened after the fill.
- A lower-timeframe intrabar replay is not implemented; the conservative OHLC rule is the fallback.

If neither stop nor target is touched within `max_holding_bars`, the trade exits at the final bar close and is labeled `maximum_holding_period`. If supplied data/window ends before the holding horizon completes, it exits at the final available close and is labeled `evaluation_end`; this is not a real stop/target resolution and is counted/warned separately.

## Explicit cost, risk and sizing assumptions

- `spread_price_units` must be positive and explicit; there is no zero-spread default.
- `slippage_price_units` (default 0) is non-negative and applied adversely to every entry and exit fill.
- Commission is `transaction_cost_per_unit_per_side + commission_per_unit_per_side`, configurable per unit per side (both non-negative; default zero). The legacy `transaction_cost_per_unit_per_side` field is retained.
- Planned risk per unit includes adverse spread/slippage at the stop and round-trip commission, so a stop-out at the reference level approximates `-1R` before gaps. If planned risk is not positive, the candidate is skipped.
- Position sizing is hypothetical: `position_units = (account_equity * risk_per_trade_fraction) / planned_risk_per_unit`. Defaults are equity 10,000 account units and 1% risk per trade. Equity is held fixed per trade (not compounded); fractional units are allowed. No leverage, margin cap, lot-size rounding, swap/financing or broker execution rules are modeled. `account_equity` must be positive and `risk_per_trade_fraction` must be in `(0, 1]`.
- **Gross P&L** uses simulated fill prices before commission (spread and slippage are embedded in those fills). **Net P&L** subtracts round-trip commission. Spread cost and slippage cost are also reported separately per simulated unit, along with gross/net account P&L and R multiples.
- These are simulated price-unit/account-unit outcomes under explicit assumptions, not actual account returns or execution evidence.

## Metrics and grouping

The report contains total trades, wins/losses/breakeven, win rate, profit factor (None when there are no losing trades), mean net expectancy in price units, maximum peak-to-trough drawdown in price units, average **planned** risk/reward from source references, average planned risk per unit, average position units, average R multiple, maximum consecutive losses, gross P&L, net P&L, commissions, spread/slippage costs, account-unit gross/net P&L, long/short statistics, per-timeframe metrics, and per-regime metrics. Market regime is classified causally with EMA20/EMA50 of closed decision-timeframe candles at the signal close (`TRENDING_UP`, `TRENDING_DOWN`, `RANGE`, `UNKNOWN`).

A configurable minimum sample warning is shown. No eligible trade outcomes yields explicit warnings rather than fabricated metrics. No profitability or predictive-accuracy claim is made.

The report records OOS start, first available development timestamp, spread/slippage/commission assumptions, account/risk sizing assumptions, signal bars evaluated, skipped signals (including overlaps while a hypothetical position is open), evidence ids for each hypothetical outcome, each simulated entry/exit timestamp, gross/net and cost fields, and exit reason. Inputs are validated for symbol/timeframe/provider consistency and strict chronological order on each decision stream. Prefix tests hold `as_of` fixed while future bars are appended and assert identical validation output.
