from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from gold_intelligence.market_data.models import Candle, MarketState, Tick, Timeframe
from gold_intelligence.market_data.provider import MarketDataError, MT5Provider


NOW = datetime(2026, 1, 1, tzinfo=timezone.utc)


class FakeRate(dict):
    """Small stand-in for MT5's named structured rate records."""


class FakeMT5:
    TIMEFRAME_M1 = 1

    def __init__(self):
        self.initialized = False
        self.rates = []

    def initialize(self, **kwargs):
        self.initialized = True
        return True

    def terminal_info(self):
        return object() if self.initialized else None

    def shutdown(self):
        self.initialized = False

    def symbol_select(self, symbol, enable):
        return symbol == "XAUUSD"

    def symbol_info_tick(self, symbol):
        return SimpleNamespace(time=1767225600, bid=2000.1, ask=2000.3)

    def copy_rates_from_pos(self, symbol, timeframe, start, count):
        return self.rates

    def last_error(self):
        return (1, "fake error")


def test_tick_conversion_and_provider_identity():
    api = FakeMT5()
    provider = MT5Provider(api=api)
    assert provider.connect()
    tick = provider.get_tick("XAUUSD")
    assert (tick.bid, tick.ask, tick.provider) == (2000.1, 2000.3, "MetaTrader5")
    assert tick.source_timestamp.tzinfo == timezone.utc


def test_disconnection_and_missing_symbol_are_handled():
    provider = MT5Provider(api=FakeMT5())
    with pytest.raises(MarketDataError, match="disconnected"):
        provider.get_tick("XAUUSD")
    provider.connect()
    with pytest.raises(MarketDataError, match="symbol unavailable"):
        provider.get_tick("GOLD")


def test_empty_history_is_not_fabricated():
    provider = MT5Provider(api=FakeMT5())
    provider.connect()
    with pytest.raises(MarketDataError, match="no candles"):
        provider.get_candles("XAUUSD", Timeframe.M1, 10)


def test_candle_conversion_is_historical():
    api = FakeMT5()
    api.rates = [FakeRate(time=1767225600, open=2000., high=2010., low=1990., close=2005., tick_volume=17)]
    provider = MT5Provider(api=api)
    provider.connect()
    candles = provider.get_candles("XAUUSD", Timeframe.M1, 1)
    assert candles[0].state is MarketState.HISTORICAL
    assert candles[0].close == 2005.


def test_models_reject_invalid_prices_and_naive_timestamps():
    with pytest.raises(ValueError):
        Tick("XAUUSD", 10, 9, NOW, NOW)
    with pytest.raises(ValueError, match="timezone-aware"):
        Candle("XAUUSD", Timeframe.M1, datetime(2026, 1, 1), 1, 2, 1, 1, 0)
