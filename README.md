# Gold Intelligence

Read-only XAUUSD market analysis desktop application. The current dashboard milestone adds a PySide6 terminal shell, embedded TradingView Lightweight Charts, a Qt WebChannel bridge, background MT5 polling, and SQLite persistence. No AI, news, signal generation, external market provider, or order functionality is included.

## Windows setup

Requires Windows, Python 3.12+ (verified target: Python 3.13.5), an installed MetaTrader 5 terminal, and a broker/demo account with XAUUSD available. PySide6 installs Qt WebEngine components; the installed Qt WebEngine runtime must be able to launch `QtWebEngineProcess.exe`.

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

Alternatively, after editable installation run `gold-intelligence`. A logged-in terminal is normally required for the MT5 Python integration. The application only reads terminal market data. It does not submit, change, or close orders.

## Tests

```powershell
python -m pytest
```

Tests use a fake provider and temporary SQLite databases; no terminal/account is needed. Qt startup tests need a functioning desktop/Qt WebEngine runtime. The chart's historical and live layers are sourced from MT5 only. A stale tick is labeled `DELAYED`, broker candle history is labeled `HISTORICAL`, and provider failures are `DISCONNECTED`. A live claim is made only for a broker tick within the configured 30-second freshness window. During closed market sessions a terminal may continue returning an old last tick; the UI indicates delayed/closed rather than manufacturing movement.

## Chart library and attribution

The dashboard bundles TradingView Lightweight Charts 5.4.0 locally, avoiding a runtime CDN dependency. The visible chart includes TradingView attribution/link. Its Apache License 2.0 notice is distributed at `src/gold_intelligence/ui/assets/LIGHTWEIGHT_CHARTS_LICENSE.txt`; the JS asset is in the same folder. Qt WebEngine's QWebChannel transport provides the Python/JavaScript bridge.

## Known limitations

- This code milestone has not been launched on the Windows development machine in this session. The user's reported Qt WebEngine smoke check is acknowledged, but no new end-to-end MT5/chart run is claimed here.
- Live tick polling is every two seconds and candle polling uses the latest three broker bars; freshness threshold is 30 seconds. Broker/session calendar is not independently queried, so the “market may be closed” message is inferred from stale tick age.
- The right-hand panel is limited to quote, tick time, selected timeframe, and current OHLC. Advanced indicators and overview/news/AI panels are out of scope.
- Linux headless test runners may need system OpenGL libraries and a Qt display/offscreen configuration to import PySide6/Qt WebEngine.

See [Architecture](docs/architecture.md) for module boundaries and execution flow.
