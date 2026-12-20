# Gold Intelligence

Read-only XAUUSD analysis desktop application. It includes deterministic indicators and market structure, multi-timeframe evidence, conditional analytical scenarios, a hypothetical walk-forward evaluation engine, a dark PySide6 dashboard, and opt-in cloud AI/news adapters. It never places or modifies trades.

## Setup (Windows / MetaTrader 5)

Requires Windows, Python 3.12+, MetaTrader 5 terminal and a broker account exposing XAUUSD. PySide6 supplies Qt WebEngine; the runtime must be able to launch `QtWebEngineProcess.exe`.

```powershell
py -3.13 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -e ".[test]"
Copy-Item .env.example .env
$env:MT5_TERMINAL_PATH = "C:\Program Files\MetaTrader 5\terminal64.exe" # optional
$env:GOLD_INTELLIGENCE_DB_PATH = "$env:LOCALAPPDATA\GoldIntelligence\market.sqlite3" # optional
python -m gold_intelligence.app
```

After editable installation, `gold-intelligence` is an equivalent entry point. The MT5 provider is read-only. No terminal/account is needed for the deterministic analysis, mocked service, or SQLite tests.

## Capabilities and boundaries

- Stage E independently analyzes M1/M5/M15/M30/H1/H4/D1 at an explicit UTC cut; unfinished bars are excluded. Missing/stale/invalid states and conflicting evidence are preserved. The weighted evidence balance is not a probability.
- Stage F emits conditional bullish/bearish/range scenarios with evidence, source-derived references, status, failure reasons and no execution.
- Stage G evaluates scenarios chronologically after a configured OOS split with explicit positive spread, optional transaction costs, conservative intrabar assumptions, performance metrics and insufficient-sample warnings. It is hypothetical price-unit analysis, not account-return evidence.
- The dashboard retains MT5/SQLite/timeframe behavior and runs provider and analysis work in its worker thread. Chart and analysis prices are sourced from broker history. Analysis timeframes not present in cache are explicitly unavailable; there is no hidden timeframe substitution.
- Cloud narrative and economic calendar are optional; configure `GOLD_AI_API_KEY`, `GOLD_AI_ENDPOINT`, `GOLD_AI_MODEL`, and/or `FINNHUB_API_KEY` as documented in [optional services](docs/optional-services.md). No credentials are required for core operation and none should be committed. Optional services are not invoked automatically by the dashboard.

See the [architecture index](docs/architecture.md), [backtest assumptions](docs/analysis-backtest.md), and [dashboard integration notes](docs/dashboard-analysis.md).

## Tests and verification notes

Run `python -m pytest`. The tests use deterministic synthetic candles and mocked network responses. Qt tests require a working PySide6 runtime and are skipped if it is unavailable. No live AI/news credentials, MT5 terminal, profitability, or Windows end-to-end run are claimed by the automated test suite.

The chart bundles TradingView Lightweight Charts 5.4.0 locally and includes visible attribution and its Apache 2.0 license notice. See `src/gold_intelligence/ui/assets/`.
