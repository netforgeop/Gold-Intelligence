# Dashboard analysis integration

## Layout

The dark PySide6 dashboard is read-only. It keeps the Lightweight Charts/QWebChannel bridge, timeframe controls, SQLite cache, and MT5 provider. The right information panel is a vertical `QScrollArea` so every section stays readable on 125% and 150% Windows display scaling without clipping. Sections are:

- **Market details** — data state, timeframe, last tick (UTC), current candle, session.
- **Multi-timeframe analysis** — summary state, evidence balance (shown as `unavailable` when the score is `None`), each expected timeframe's availability/freshness/closed candle count/latest close, as-of timestamp, and summary explanation. States include MISSING, PARTIAL, STALE, INSUFFICIENT, MIXED, and feed DISCONNECTED.
- **Scenarios** — bullish/bearish/range scenario status, decision timeframe, entry/watch, invalidation, targets, planned R:R, evidence identifiers, conflicts and failure reasons. Analytical only.
- **AI commentary (optional)** — analyst card with validated verdict, entry, stop loss, target, news, reason, market-structure/disagreement analysis, alternative scenario and caveats from the optional `CloudAdvisor`, or an explicit not-configured/unavailable message naming the required environment variables. The AI explanation is aligned to the deterministic validated setup and cannot change its action or prices.
- **Trade setup (deterministic)** — `TradeSetupPanel` shows the validated setup without any AI: BUY/SELL/WAIT, MARKET vs PENDING entry, entry zone or price, stop loss, TP1–TP3 with risk/reward, expiry, invalidation, regime, volatility, evidence quality, supporting/contradicting strategies and a Persian explanation. When no setup passes validation it explicitly shows WAIT and the rejection reason.
- **Economic calendar (optional)** — next 7 days from the optional `FinnhubCalendar` with UTC event time, currency, impact, actual/forecast/previous when supplied, retrieval time, stale flag and source, or an explicit not-configured/unavailable message. Events are never invented.
- **Technical indicators** — EMA20/50/100/200, Wilder RSI(14) and ATR(14) for the selected timeframe, taken from the existing `analysis` report. Warm-up values display `unavailable (warm-up)`; missing/invalid timeframes display an explicit unavailable reason.
- **Market structure** — structure bias, confirmed swing counts for HH, HL, LH, LL, EQH, EQL, recent confirmed swings, BOS/CHoCH counts and recent confirmed break events, plus a separate count of unconfirmed potential swings that are excluded from bias and breaks.
- **Support & resistance** — confirmed supports and resistances with touch counts and strength scores; warnings when no level qualifies.
- **Supply & demand** — confirmed zones with direction, price range, freshness, retest count and invalidation time; developing zones are listed separately and labeled `DEVELOPING (UNCONFIRMED)` and are never asserted as confirmed.
- **Backtesting** — hypothetical walk-forward validation for the selected timeframe using the existing backtesting module. The dashboard scores at most the last 120 closed decision-timeframe bars after a fixed out-of-sample split, uses the latest broker tick spread as the explicit positive cost assumption, and displays its default commission (0/side), slippage (0/fill), hypothetical risk sizing (equity 10,000, 1% risk per trade), fixed rules and no optimization. It reports signals evaluated, skipped signals, sample size, wins/losses/breakeven, win rate, expectancy, maximum drawdown, profit factor, average R multiple, average planned R:R, gross P&L, net P&L after commission, spread/slippage costs, by-timeframe and by-regime metrics, recent hypothetical trades with exit reason and R multiple, and warnings. If no broker spread or no closed history exists, the section shows an explicit unavailable reason instead of inventing values. The adapter (`run_dashboard_backtest`) can configure commission, slippage, account equity and risk fraction; the UI does not expose input controls for them, and results remain hypothetical, not evidence of profitability.

## Chart integration

`chart.html` contains a clean inline script that always parses. It initializes TradingView Lightweight Charts 5.4.0 locally, keeps the QWebChannel `marketBridge`, and renders source-backed overlays:

- Candlesticks from the selected timeframe's broker history.
- EMA20/50/100/200 line overlays computed with the existing `calculate_ema` indicator module over closed candles only.
- Nearest confirmed support/resistance levels as dashed price lines (the scrollable panel lists all confirmed levels).
- Nearest active confirmed supply/demand zone boundaries, labeled `(CONFIRMED)`; any displayed developing zone uses a dotted, dimmed style and an `(UNCONFIRMED)` label.
- Recent confirmed BOS/CHoCH markers only; unconfirmed potential swings are never drawn as confirmed events.
- Scenario entry/watch, invalidation and target price lines when the scenario provides source-derived references.

Overlays are cleared immediately on timeframe change and replaced by the next analysis snapshot for the selected timeframe. Snapshots whose decision timeframe does not match the visible chart are ignored, so stale overlays cannot be applied to new candles. Developing/unconfirmed evidence is visually distinct and never labeled confirmed.

## Missing, stale and invalid data

Missing timeframe caches remain explicitly MISSING with zero candles and no price; nothing is fabricated, substituted or resampled. Stale data stays visible with STALE freshness and is excluded from active confluence. When the summary score is `None`, the panel shows `evidence balance unavailable`; every panel handler is guarded so an unavailable or malformed snapshot shows an `Analysis unavailable` message and later valid snapshots still update the dashboard.

## Threading and persistence

Provider polling, SQLite writes, snapshot analysis, scenario generation, EMA overlay building, walk-forward backtesting and optional AI/calendar requests stay on the existing `MarketWorker` QThread. The dashboard backtest is cached by selected timeframe, cached-candle positions and observed spread, so it is recomputed only when one of those changes rather than on every poll. Optional enrichment is refreshed on the first snapshot and on timeframe change, then cached for `enrichment_interval_seconds` (default 300 seconds) so providers are not contacted on every poll. The GUI thread only formats immutable report/scenario/enrichment objects into labels and sends chart JavaScript. The new validation, sensitivity, scenario-quality and data-quality APIs are synchronous analysis functions and are not called from the GUI thread. SQLite persistence and all existing analysis algorithms are unchanged. Updates for a different decision timeframe are ignored, and when no keys are configured the sections show explicit messages instead of placeholder AI or calendar data.

Prices and levels are derived only from broker candles. Historical chart prices remain labeled historical; the panel disclaims scenarios and backtests as analytical-only/hypothetical. Dashboard regression tests require PySide6 and Qt WebEngine and are skipped only where Qt is not installed.
