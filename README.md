# Gold Intelligence

Read-only XAUUSD analysis desktop application. It includes deterministic indicators and market structure, multi-timeframe evidence, conditional analytical scenarios, a hypothetical walk-forward evaluation engine, a dark PySide6 dashboard with a scrollable analysis panel and chart overlays, and opt-in cloud AI/news adapters. It never places or modifies trades.

## Setup (Windows / MetaTrader 5)

Requires Windows, Python 3.12+, MetaTrader 5 terminal and a broker account exposing XAUUSD. PySide6 supplies Qt WebEngine; the runtime must be able to launch `QtWebEngineProcess.exe`.

```powershell
py -3.13 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -e ".[test]"
Copy-Item .env.example .env
# Edit .env to set optional GOLD_AI_API_KEY/GOLD_AI_ENDPOINT/GOLD_AI_MODEL and FINNHUB_API_KEY
$env:MT5_TERMINAL_PATH = "C:\Program Files\MetaTrader 5\terminal64.exe" # optional
$env:GOLD_INTELLIGENCE_DB_PATH = "$env:LOCALAPPDATA\GoldIntelligence\market.sqlite3" # optional
python -m gold_intelligence.app
```

After editable installation, `gold-intelligence` is an equivalent entry point. The MT5 provider is read-only. No terminal/account is needed for the deterministic analysis, mocked service, or SQLite tests.

## Run the desktop app (end user)

Double-click `Gold Intelligence.cmd` in this folder to start the dashboard on Windows. It uses the project `.venv` (without a console window) and stores local candles in `data\gold_intelligence.sqlite3` unless `GOLD_INTELLIGENCE_DB_PATH` is already set. MetaTrader 5 must be installed and signed in to a broker account that provides XAUUSD. The app is read-only and never places or modifies orders.

To enable the optional AI commentary and economic calendar, copy `.env.example` to `.env` in this folder and fill `GOLD_AI_API_KEY`, `GOLD_AI_ENDPOINT`, `GOLD_AI_MODEL` and/or `FINNHUB_API_KEY`, then restart the app. The app loads `.env` automatically; existing environment variables take precedence. Without keys, the AI and calendar sections show explicit not-configured messages and core analysis works normally.

## Capabilities and boundaries

- Stage E independently analyzes M1/M5/M15/M30/H1/H4/D1 at an explicit UTC cut; unfinished bars are excluded. Missing/stale/invalid states and conflicting evidence are preserved. The weighted evidence balance is not a probability.
- Stage F emits conditional bullish/bearish/range scenarios with evidence, source-derived references, status, failure reasons and no execution.
- Stage G evaluates scenarios chronologically after a configured OOS split with explicit positive spread, configurable slippage and commission, gross/net P&L, conservative same-candle stop-first handling, hypothetical risk-per-trade sizing, performance metrics and insufficient-sample warnings. Multi-window in-sample/out-of-sample walk-forward evaluation, one-factor cost sensitivity, scenario quality tracking and candle data-quality inspection are provided as deterministic read-only APIs. All results are hypothetical, not account-return evidence or profitability claims.
- The dashboard retains MT5/SQLite/timeframe behavior and runs provider, analysis and dashboard backtesting work in its worker thread. The scrollable right panel shows market details, multi-timeframe analysis, scenarios, indicators (EMA20/50/100/200, RSI, ATR), market structure (HH/HL/LH/LL/EQH/EQL, BOS/CHoCH), support/resistance, supply/demand and hypothetical backtesting for the selected timeframe. The chart renders broker candles with EMA overlays, nearest confirmed support/resistance and supply/demand zone lines, recent confirmed BOS/CHoCH markers and scenario entry/invalidation/target lines; developing zones are dotted and labeled UNCONFIRMED. Chart and analysis prices are sourced from broker history. Analysis timeframes not present in cache are explicitly unavailable; there is no hidden timeframe substitution. A `None` evidence balance is shown as unavailable, and missing or stale states are preserved in the panel.
- Strategy engine and trade validation: independent deterministic modules (`analysis/strategies/`) for trend following, confirmed breakout, liquidity sweep, order-block/FVG retest, supply/demand, range mean reversion and Wyckoff spring/upthrust return their own direction, zones, stop, invalidation, evidence, freshness and confidence. A market-regime classifier (`analysis/regime.py`) labels trend, range, breakout, false breakout and volatility regime. The strict validator (`analysis/trade_setup.py`) builds a MARKET or PENDING setup with ATR-bounded stops, up to three source-derived targets, cost-aware risk/reward minimums, expiry and invalidation, and returns explicit WAIT for stale data, strategy conflict, higher-timeframe opposition, broken/too-far entries, invalid/too-wide stops, already-reached targets or insufficient reward after spread/slippage/commission. The dashboard shows this validated setup in a deterministic card; AI output is forced to the validated action and prices. Independent chronological strategy backtesting with out-of-sample split, cost stress, parameter sensitivity and baseline comparison is in `analysis/strategy_backtest.py`. See [strategies and validation](docs/strategies-and-validation.md).
- Cloud narrative and economic calendar are optional; configure `GOLD_AI_API_KEY`, `GOLD_AI_ENDPOINT`, `GOLD_AI_MODEL`, and/or `FINNHUB_API_KEY` in `.env` or the environment as documented in [optional services](docs/optional-services.md). The dashboard worker calls them when configured, off the GUI thread and throttled (default once per 5 minutes, refreshed on timeframe change), and shows their results in dedicated scroll-panel sections. AI output explains the validated setup and strategy disagreements only; its action and entry/stop/target values are overwritten from the deterministic validated setup and an invalid setup can never become BUY or SELL; calendar events come only from Finnhub. Without keys the sections show explicit not-configured messages. No credentials are required for core operation and none should be committed.

See the [architecture index](docs/architecture.md), [backtest assumptions](docs/analysis-backtest.md), [validation, scenario quality and data integrity](docs/analysis-validation.md), and [dashboard integration notes](docs/dashboard-analysis.md).

## Tests and verification notes

Run `python -m pytest`. The tests use deterministic synthetic candles and mocked network responses. Analysis tests cover lookahead/leakage boundaries for indicators, structure, levels, zones, scenarios and backtests, conservative fill handling, spread/slippage/commission accounting, risk sizing, multi-window boundaries, cost sensitivity, scenario quality/overlap tracking and candle data integrity. Dashboard tests cover chart JavaScript initialization, candle rendering, price-line/EMA/marker updates, scrollable panel layout, every timeframe button, all analysis sections, unavailable/None-score snapshots, missing/stale timeframes and worker-thread responsiveness. Qt tests require a working PySide6 and Qt WebEngine runtime and are skipped if Qt is unavailable. No live AI/news credentials, MT5 terminal, profitability, or Windows end-to-end run are claimed by the automated test suite.

The chart bundles TradingView Lightweight Charts 5.4.0 locally and includes visible attribution and its Apache 2.0 license notice. See `src/gold_intelligence/ui/assets/`.
