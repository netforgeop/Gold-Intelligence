from datetime import datetime, timezone

from gold_intelligence.market_data.models import Candle, Timeframe
from gold_intelligence.storage.sqlite_repository import SQLiteCandleRepository


def candle(close=2010.0):
    return Candle("XAUUSD", Timeframe.M5, datetime(2026, 1, 1, tzinfo=timezone.utc),
                  2000.0, 2020.0, 1990.0, close, 25)


def test_sqlite_round_trip_and_upsert(tmp_path):
    repo = SQLiteCandleRepository(tmp_path / "market.db")
    assert repo.save_candles([candle()]) == 1
    assert repo.save_candles([candle(2012.0)]) == 1
    rows = repo.get_candles("XAUUSD", Timeframe.M5, 10)
    assert len(rows) == 1
    assert rows[0].close == 2012.0
    assert rows[0].provider == "MetaTrader5"


def test_invalid_limit_rejected(tmp_path):
    repo = SQLiteCandleRepository(tmp_path / "market.db")
    try:
        repo.get_candles("XAUUSD", Timeframe.M5, 0)
    except ValueError as exc:
        assert "positive" in str(exc)
    else:
        raise AssertionError("expected invalid limit rejection")
