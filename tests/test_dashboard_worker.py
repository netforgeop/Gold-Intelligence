from datetime import datetime, timedelta, timezone

import pytest
try:
    from PySide6.QtWidgets import QApplication
except (ImportError, OSError) as exc:
    pytest.skip(f"Qt runtime is not available on this host: {exc}", allow_module_level=True)

from gold_intelligence.analysis.multi_timeframe import MultiTimeframeConfig
from gold_intelligence.market_data.models import Candle, MarketState, Tick, Timeframe
from gold_intelligence.ui.worker import MarketWorker
from gold_intelligence.storage.sqlite_repository import SQLiteCandleRepository


class FakeProvider:
    def __init__(self):
        self.connected = False
        self.fail_connect = False
        self.tick_time = datetime.now(timezone.utc)
        self.timeframes = []
        self.closed = False
        self.fail_tick_once = False

    def connect(self):
        if self.fail_connect:
            raise RuntimeError("terminal unavailable")
        self.connected = True
        return True

    def disconnect(self):
        self.connected = False
        self.closed = True

    def is_connected(self):
        return self.connected

    def get_tick(self, symbol):
        if self.fail_tick_once:
            self.fail_tick_once = False
            self.connected = False
            raise RuntimeError("terminal connection lost")
        return Tick(symbol, 2000.0, 2000.2, self.tick_time, datetime.now(timezone.utc))

    def get_candles(self, symbol, timeframe, count):
        self.timeframes.append(timeframe)
        stamp = datetime(2026, 1, 1, tzinfo=timezone.utc)
        return [Candle(symbol, timeframe, stamp, 1999, 2001, 1998, 2000, 5)]


def app():
    return QApplication.instance() or QApplication([])


def test_worker_freshness_history_and_tick_candle_update(tmp_path):
    app()
    provider = FakeProvider()
    repo = SQLiteCandleRepository(tmp_path / "worker.db")
    worker = MarketWorker(provider, repo, poll_interval_ms=60000)
    statuses, hist, updates, ticks = [], [], [], []
    worker.status_changed.connect(lambda state, detail: statuses.append(state))
    worker.candles_ready.connect(lambda candles, state: hist.append((candles, state)))
    worker.candle_update.connect(lambda candle, state: updates.append((candle, state)))
    worker.tick_ready.connect(lambda tick, state: ticks.append((tick, state)))
    worker.start()
    assert hist and hist[0][1] == MarketState.HISTORICAL.value
    assert updates[-1][1] == MarketState.LIVE.value
    assert ticks[-1][1] == MarketState.LIVE.value
    assert repo.get_candles("XAUUSD", Timeframe.M1, 10)
    worker.stop()


def test_stale_tick_is_delayed_not_live(tmp_path):
    app()
    provider = FakeProvider()
    provider.tick_time = datetime.now(timezone.utc) - timedelta(minutes=5)
    worker = MarketWorker(provider, SQLiteCandleRepository(tmp_path / "stale.db"), stale_after_seconds=10)
    observed = []
    worker.tick_ready.connect(lambda tick, state: observed.append(state))
    worker.poll_once()
    assert observed == [MarketState.DELAYED.value]
    worker.stop()


def test_connection_failure_reports_disconnected_and_retry_can_recover(tmp_path):
    app()
    provider = FakeProvider()
    provider.fail_connect = True
    worker = MarketWorker(provider, SQLiteCandleRepository(tmp_path / "retry.db"))
    states = []
    worker.status_changed.connect(lambda state, detail: states.append(state))
    worker.poll_once()
    assert states[-1] == MarketState.DISCONNECTED.value
    provider.fail_connect = False
    worker.poll_once()
    assert provider.connected
    assert MarketState.LIVE.value in states
    worker.stop()


def test_connection_loss_is_reconnected_on_next_poll(tmp_path):
    app()
    provider = FakeProvider()
    worker = MarketWorker(provider, SQLiteCandleRepository(tmp_path / "loss.db"))
    states = []
    worker.status_changed.connect(lambda state, detail: states.append(state))
    worker.poll_once()
    provider.fail_tick_once = True
    worker.poll_once()
    assert states[-1] == MarketState.DISCONNECTED.value
    worker.poll_once()
    assert provider.connected
    assert states[-1] == MarketState.LIVE.value
    worker.stop()


def test_timeframe_switch_fetches_requested_history(tmp_path):
    app()
    provider = FakeProvider()
    worker = MarketWorker(provider, SQLiteCandleRepository(tmp_path / "tf.db"))
    history = []
    worker.candles_ready.connect(lambda candles, state: history.append(candles[0].timeframe))
    worker.set_timeframe(Timeframe.H4.value)
    assert worker.timeframe is Timeframe.H4
    assert provider.timeframes[-1] is Timeframe.H4
    assert set(provider.timeframes) == set(MultiTimeframeConfig().timeframes)
    assert history == [Timeframe.H4]
