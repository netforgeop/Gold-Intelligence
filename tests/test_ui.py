import pytest
try:
    from PySide6.QtWidgets import QApplication
except (ImportError, OSError) as exc:
    pytest.skip(f"Qt runtime is not available on this host: {exc}", allow_module_level=True)

from gold_intelligence.market_data.models import Candle, MarketState, Tick, Timeframe
from gold_intelligence.ui.main_window import TradingDashboard
from gold_intelligence.storage.sqlite_repository import SQLiteCandleRepository
from datetime import datetime, timezone

class FakeProvider:
    def __init__(self): self.connected = False
    def connect(self): self.connected = True; return True
    def disconnect(self): self.connected = False
    def is_connected(self): return self.connected
    def get_tick(self, symbol):
        now = datetime.now(timezone.utc)
        return Tick(symbol, 2000, 2000.2, now, now)
    def get_candles(self, symbol, timeframe, count):
        return [Candle(symbol, timeframe, datetime(2026,1,1,tzinfo=timezone.utc), 1999,2001,1998,2000,3)]


def test_dashboard_starts_with_chart_and_all_timeframes(qt_app, tmp_path):
    window = TradingDashboard(FakeProvider(), SQLiteCandleRepository(tmp_path / "ui.db"))
    try:
        assert window.windowTitle().startswith("Gold Intelligence")
        assert window.chart is not None
        assert len(window.tf_buttons) == 7
        assert set(window.tf_buttons) == set(Timeframe)
    finally:
        window.close()


def test_current_candle_uses_a_real_line_break(qt_app, tmp_path):
    window = TradingDashboard(FakeProvider(), SQLiteCandleRepository(tmp_path / "newline.db"))
    candle = Candle("XAUUSD", Timeframe.M1, datetime(2026, 1, 1, tzinfo=timezone.utc),
                    1999, 2001, 1998, 2000, 3)
    try:
        window._on_candle_update(candle, MarketState.DELAYED.value)
        assert "\\n" not in window.candle_detail.text()
        assert "\n" in window.candle_detail.text()
    finally:
        window.close()


def test_chart_header_shows_feed_state_and_immediate_timeframe(qt_app, tmp_path):
    window = TradingDashboard(FakeProvider(), SQLiteCandleRepository(tmp_path / "status.db"))
    try:
        window.feed_state = MarketState.DELAYED.value
        window._update_chart_status()
        assert window.chart_status.text() == "MT5 HISTORY · DELAYED · M1"
        window._choose_timeframe(Timeframe.H4.value)
        assert window.current_timeframe is Timeframe.H4
        assert window.chart_status.text() == "MT5 HISTORY · DELAYED · H4"
        window._on_status(MarketState.LIVE.value, "Fresh broker tick")
        assert window.chart_status.text() == "MT5 HISTORY + LIVE BAR · LIVE · H4"
        window._on_status(MarketState.DISCONNECTED.value, "MT5 lost")
        assert window.market_state.text() == MarketState.DISCONNECTED.value
        assert MarketState.DISCONNECTED.value in window.status_text.text()
        assert window.chart_status.text() == "MT5 HISTORY · DISCONNECTED · H4"
    finally:
        window.close()


# pytest-qt is deliberately not required; provide a QApplication fixture.
@pytest.fixture(scope="session")
def qt_app():
    return QApplication.instance() or QApplication([])
