# Architecture — desktop dashboard milestone

## Modules and ownership

- `market_data/models.py` — immutable provider-attributed Tick/Candle data, UTC timestamps, supported timeframe enum, validation, and explicit LIVE/DELAYED/HISTORICAL/DISCONNECTED states.
- `market_data/provider.py` — read-only MT5 provider. All API use stays in the worker thread. No order API is present.
- `storage/sqlite_repository.py` — candle contract and SQLite persistence. Conflict key `(symbol, timeframe, timestamp, provider)` prevents duplicate rows while retaining provenance.
- `ui/worker.py` — QObject moved to a dedicated QThread. Connects/reconnects, fetches historical rates and ticks, assesses tick freshness, persists broker candle data and emits Qt signals. Poll interval is at least 1 second (dashboard default 2 seconds); tick live threshold defaults to 30 seconds.
- `ui/main_window.py` — responsive dark PySide6 shell, timeframe controls, quote/status panels, QWebEngineView and QWebChannel.
- `ui/chart.html` and `ui/assets/` — local TradingView Lightweight Charts build, historical setData and latest broker-bar updates, plus visible attribution/license.
- `analysis/` — standalone deterministic calculations over normalized candles. Indicators, confirmed market structure, support/resistance, and rule-based supply/demand do not import PySide6, MT5 connection code, AI providers, or execution. Each analysis method accepts an explicit `as_of` time and excludes candles whose timeframe close is later. Detailed rules: [Stage C](analysis-market-structure.md), [Stage D](analysis-levels-zones.md), [Stage E](analysis-multi-timeframe.md), [Stage F](analysis-scenarios.md), [Stage G](analysis-backtest.md), and [dashboard analysis](dashboard-analysis.md), and [optional AI/news services](optional-services.md).

## Data flow

On startup the worker emits cached database history marked HISTORICAL, then attempts terminal connection and fetches actual broker history for the selected timeframe. Incoming actual tick records are timestamp-checked before the UI can label the connection LIVE. Stale data is DELAYED; provider failures are DISCONNECTED. The worker polls actual broker bars and upserts them in SQLite; it does not infer OHLC candles from tick values. The most recent broker bar updates the displayed series without replacing the whole historical dataset.

Timeframe requests are queued to the worker thread. All MT5 and SQLite work is performed there; UI slots and chart JavaScript calls execute on the main thread. QWebChannel exposes `requestTimeframe` from JavaScript and delivers status changes to JavaScript. UTC is retained in model and DB and converted to Unix seconds for Lightweight Charts.

## Scope and safety

MT5 adapter operations are initialize/shutdown, connectivity check, symbol selection for reads, tick read, and rates read. There are no order placement/modification/close functions. No external price source, AI, news, forecasts, or signal generation is added. All chart values must originate in provider candles; there are no sample or simulated values.

## Dependencies / licensing

PySide6's Qt WebEngine and WebChannel are required. Lightweight Charts 5.4.0 is bundled at `ui/assets/lightweight-charts.standalone.production.js` to avoid CDN/runtime network dependence. TradingView attribution is shown in the embedded page; the accompanying Apache 2.0 license notice is bundled beside the asset.

## Known operational limitations

No MT5 market-session calendar is queried: market closed is inferred from a stale last tick. A terminal's last known tick may itself be old after the market closes; it is shown as DELAYED, not LIVE. If terminal calls hang beyond their vendor timeout, the worker thread can remain occupied; the GUI remains separate but graceful shutdown duration depends on MT5 call completion. Windows end-to-end startup and open-market behavior remain to be exercised on the user's actual machine before those are claimed verified.
