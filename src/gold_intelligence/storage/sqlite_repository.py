"""SQLite storage for normalized candles."""
from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Protocol, Sequence

from gold_intelligence.market_data.models import Candle, MarketState, Timeframe


class CandleRepository(Protocol):
    def save_candles(self, candles: Sequence[Candle]) -> int: ...
    def get_candles(self, symbol: str, timeframe: Timeframe, limit: int) -> list[Candle]: ...


class SQLiteCandleRepository:
    def __init__(self, path: str | Path) -> None:
        self.path = str(path)
        if self.path != ":memory:":
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        with self._connection() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS candles (
                symbol TEXT NOT NULL, timeframe TEXT NOT NULL, timestamp TEXT NOT NULL,
                open REAL NOT NULL, high REAL NOT NULL, low REAL NOT NULL, close REAL NOT NULL,
                tick_volume INTEGER NOT NULL, provider TEXT NOT NULL,
                PRIMARY KEY (symbol, timeframe, timestamp, provider))""")

    def _connection(self) -> sqlite3.Connection:
        return sqlite3.connect(self.path)

    def save_candles(self, candles: Sequence[Candle]) -> int:
        rows = [(c.symbol, c.timeframe.value, c.timestamp.isoformat(), c.open, c.high, c.low,
                 c.close, c.tick_volume, c.provider) for c in candles]
        with self._connection() as db:
            before = db.total_changes
            db.executemany("INSERT INTO candles VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?) "
                           "ON CONFLICT(symbol, timeframe, timestamp, provider) DO UPDATE SET "
                           "open=excluded.open, high=excluded.high, low=excluded.low, "
                           "close=excluded.close, tick_volume=excluded.tick_volume", rows)
            return db.total_changes - before

    def get_candles(self, symbol: str, timeframe: Timeframe, limit: int) -> list[Candle]:
        if limit <= 0:
            raise ValueError("limit must be positive")
        with self._connection() as db:
            rows = db.execute("SELECT symbol,timeframe,timestamp,open,high,low,close,tick_volume,provider "
                              "FROM candles WHERE symbol=? AND timeframe=? "
                              "ORDER BY timestamp DESC LIMIT ?", (symbol, timeframe.value, limit)).fetchall()
        result = [Candle(r[0], Timeframe(r[1]), datetime.fromisoformat(r[2]), *r[3:8],
                         provider=r[8], state=MarketState.HISTORICAL) for r in rows]
        return list(reversed(result))
