# Architecture — MVP 0.1 foundation

## Current boundaries

- `config.py`: immutable environment-backed settings; no credentials.
- `market_data/models.py`: immutable typed `Tick` and `Candle` values, UTC normalization, OHLC and price validation, timeframe definitions, and explicit market-state enum.
- `market_data/provider.py`: `MarketDataProvider` protocol and `MT5Provider` read-only adapter. MT5 is imported lazily so unit tests run without the package or terminal. Tests can inject a compatible API object.
- `storage/sqlite_repository.py`: `CandleRepository` protocol and SQLite implementation. Candle uniqueness is `(symbol, timeframe, timestamp, provider)`, preserving provenance and avoiding cross-provider price mixing.
- `tests/`: hardware-independent unit tests using a fake MT5 interface and temporary SQLite databases.

## Data flow planned for later milestones

A worker/background service will call provider methods, map successful results into typed models, and persist candle history. A Qt signal/slot boundary will deliver immutable values/status to the GUI thread. No MT5 call will run in a widget callback. Provider loss, empty data, unavailable symbols, and stale source timestamps must produce non-live status rather than fallback/sample values. Historical bars remain historical; live status will require fresh tick data under a documented freshness threshold.

The chart stage is gated on validating Qt WebEngine + TradingView Lightweight Charts in the supported Windows environment. It will not be replaced silently if compatibility blocks that route.

## Read-only boundary

The adapter has no order methods and makes no order-related calls. It reads terminal status, symbol availability, ticks, and historical rates only. External APIs, AI, forecasts, signal generation, and execution are outside MVP 0.1.

## Current limitations

This stage does not yet provide a GUI, worker orchestration, tick freshness policy, candle polling, migrations, or live terminal verification. Configuration currently uses environment variables directly; `.env.example` documents expected local values, but `.env` parsing is not bundled. The MT5 adapter has not been exercised against an installed Windows terminal in this environment. Verify the installed MT5 Python package's rate record fields and timeframe constants on Windows before declaring end-to-end behavior.
