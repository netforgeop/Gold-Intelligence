# Gold Intelligence

Read-only XAUUSD market analysis desktop application. MVP 0.1 foundation currently provides typed market data contracts, a read-only MetaTrader 5 adapter, and local SQLite candle persistence. The dashboard is intentionally not part of this foundation stage.

## Requirements

- Python 3.12+
- Windows with MetaTrader 5 terminal installed for live provider use
- MT5 terminal logged in and XAUUSD visible/available to the terminal

## Setup (Windows PowerShell)

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -e ".[test]"
Copy-Item .env.example .env
```

Configure `MT5_TERMINAL_PATH` only if automatic terminal discovery is unsuitable. Configure `GOLD_INTELLIGENCE_DB_PATH` for a different local SQLite location. `.env` is ignored by Git; the foundation reads OS environment variables and does not automatically parse `.env` yet.

## Tests

No MetaTrader terminal or network access is required:

```powershell
python -m pytest
```

The provider tests inject a fake MT5 API and verify conversion, disconnection, unavailable symbols, and empty history. Tests do not provide price data to the application at runtime.

## Scope and safety

The MT5 adapter only initializes/shuts down the terminal, checks terminal connectivity, selects symbols for reading, and reads ticks/rates. It exposes no order placement, modification, or close operation. Historical bars are labeled `HISTORICAL`; current tick values carry MT5 source time and local receive time. No prices are generated or substituted. UI, background polling, freshness-state policy, chart integration, news, AI, and trading features are not implemented in this stage.

See [Architecture](docs/architecture.md) for module boundaries and known limitations.
