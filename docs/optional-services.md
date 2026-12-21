# Optional cloud enrichment (AI commentary and economic calendar)

The deterministic analysis engine is authoritative and works without internet credentials. The optional services below add explanatory text and calendar context; they cannot change indicators, structure, levels, zones, scenarios or backtest results, and they are never treated as price direction, probability or trade instructions.

## Configuration and `.env`

Copy `.env.example` to `.env` in the project folder and fill only the values you want to enable. On startup, `gold_intelligence.app` calls `load_env_file()`, which reads `.env` from the current working directory and then from the project root. Existing environment variables are never overwritten. Lines starting with `#`, blank lines, a `[TEMPLATE]` line, an optional `export ` prefix and matching single/double quotes are handled; other lines are ignored. `.env` is in `.gitignore` and must never be committed.

- `GOLD_AI_API_KEY`, `GOLD_AI_ENDPOINT`, `GOLD_AI_MODEL` — enable `CloudAdvisor`. All three are required. The endpoint can be any OpenAI-compatible chat-completions provider.
- `FINNHUB_API_KEY` — enables `FinnhubCalendar`.
- `MT5_TERMINAL_PATH` and `GOLD_INTELLIGENCE_DB_PATH` — existing optional application settings, also read from `.env`.

No key is embedded in the application. After editing `.env`, restart the desktop app.

## `CloudAdvisor`

`CloudAdvisor` in `services/ai_advisor.py` is an optional OpenAI-compatible chat-completions adapter. It sends only the caller-provided technical snapshot, requests JSON-only output, imposes 50 KB input / 64 KB response limits, an 8-second timeout and a serialized minimum request interval, then validates the JSON keys `action`, `summary`, `entry`, `stop_loss`, `take_profit`, `target`, `news`, `caveats`, `analysis` and `alternatives`. Provider output is explanatory Persian text only. After the call, `services/enrichment.py:align_advisor_with_setup()` overwrites the action, entry, stop loss, take profit and target from the deterministic validated trade setup, forces WAIT for invalid setups and translates common English trading words. Missing credentials, provider errors, timeouts, malformed responses and schema violations return an explicit unavailable result without exposing secrets.

The dashboard builds this snapshot with `services/enrichment.py:build_technical_snapshot()`. It contains bounded deterministic evidence: symbol, decision timeframe, summary state/score, market regime, per-timeframe indicator/structure/levels/zones summaries, independent strategy results with disagreements, the validated trade setup (action, MARKET/PENDING entry, stop, targets with R:R, expiry, reasons, Persian explanation), scenarios, optional dashboard backtest summary and fixed analyst instructions. It contains no credentials, account data or raw candle history, and is kept below 50 KB.

## `FinnhubCalendar`

`FinnhubCalendar` in `services/news_calendar.py` uses Finnhub's documented economic-calendar JSON endpoint (not page scraping). It returns UTC event time, event/currency/impact, actual/estimate/previous when supplied, source, retrieval timestamp and explicit unavailable/stale state. The calendar range is limited to 32 days and the response size is bounded. Missing values stay `None`; no event is invented. API terms, availability and subscription limits are controlled by Finnhub.

## Dashboard integration and threading

The dashboard invokes both optional services from the existing `MarketWorker` QThread after a valid analysis snapshot, never on the GUI thread. The first snapshot and each selected-timeframe change refresh immediately; otherwise results are reused for `enrichment_interval_seconds` (default 300 seconds) so normal polling does not repeatedly contact external providers. A setting of `0` disables the interval cache (used by tests). If a provider call raises, the worker emits an explicit unavailable result and updates still arrive.

The scrollable right panel has two labeled sections:

- **AI COMMENTARY · OPTIONAL** — shows the provider summary, caveats, decision timeframe and calculation time, with a reminder that it is not a prediction, direction or trade instruction. When unconfigured, it says so and names `GOLD_AI_API_KEY`, `GOLD_AI_ENDPOINT` and `GOLD_AI_MODEL`, and notes that technical analysis, scenarios and backtest do not depend on AI.
- **ECONOMIC CALENDAR · OPTIONAL** — shows the next 7 days from Finnhub, retrieval time, up to 8 events (UTC time, currency, impact, event, actual/forecast/previous where supplied), remaining count, stale flag and source. When unconfigured, it says so and names `FINNHUB_API_KEY`; no events are invented.

Updates whose decision timeframe differs from the selected chart timeframe are ignored. On timeframe change the sections show a waiting message until the matching update arrives; while analysis is unavailable they show an explicit unavailable message.

## Honest limitations

These adapters are optional and provider-independent of MT5 and technical calculations. Automated tests use mocked responses/local fakes and validate errors, schema, threading, caching, payload bounds and provenance without external calls. This repository's verification environment had no live AI or Finnhub credentials, so a real external provider call was not exercised; the user must supply valid keys in `.env` to enable live responses. The deterministic dashboard remains fully functional without them.
