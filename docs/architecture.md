# Architecture and boundaries

## Modules

- `market_data/` — normalized UTC candle/tick models and the read-only MT5 provider. There is no order placement API.
- `storage/` — SQLite candle repository keyed by symbol/timeframe/time/provider.
- `analysis/` — provider-independent deterministic indicators, structure, levels/zones, multi-timeframe evidence, scenarios, chronological hypothetical validation, and a dashboard snapshot adapter. It imports neither PySide6 nor MT5 connection code.
- `ui/` — dark PySide6 shell, local Lightweight Charts asset and QWebChannel, plus a worker thread for provider, persistence, and analysis work.
- `services/` — opt-in cloud AI and Finnhub economic-calendar adapters. They do not determine technical direction and are not automatically invoked by the dashboard.

Detailed documentation: [market structure](analysis-market-structure.md), [levels/zones](analysis-levels-zones.md), [multi-timeframe analysis](analysis-multi-timeframe.md), [scenarios](analysis-scenarios.md), [walk-forward validation](analysis-backtest.md), [dashboard analysis](dashboard-analysis.md), and [optional AI/news services](optional-services.md).

## Data and timing

Market timestamps are retained in UTC. Analysis accepts explicit `as_of` cuts and excludes unfinished candles. Each timeframe is independently analyzed; absent, invalid, stale, partial, and conflicting data remain explicit. The confluence score is a descriptive weighted evidence balance, never a movement probability. Scenarios require traceable source evidence and never place trades. Backtesting separates a fixed development warm-up period from OOS scoring, applies required explicit costs, and uses conservative OHLC ambiguity assumptions.

The dashboard worker operates outside the GUI thread, loads selected broker history, persists source candles, and emits snapshots. Available entry/watch, invalidation and target references are shown as chart price lines. Cache-only timeframes are visibly unavailable when no broker history for them has been fetched; the app does not fabricate or resample candles. Quotes and historical candles retain distinct state labels.

## Safety and honest limitations

No guaranteed prediction, unvalidated probability, auto-trading, or order functionality exists. AI output is optional untrusted narrative and news results carry provider and retrieval provenance. Credentials are environment-only and must not enter Git. External services have not been exercised with live keys. PySide6 is unavailable in the current test runner, so dashboard runtime tests are skipped; Windows MT5/Qt WebEngine end-to-end behavior also requires a user-machine smoke test. Backtest performance is not evidence of profitability; small or empty samples receive warnings.
