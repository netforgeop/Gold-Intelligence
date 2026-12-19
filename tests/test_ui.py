import pytest
try:
    from PySide6.QtWidgets import QApplication
except (ImportError, OSError) as exc:
    pytest.skip(f"Qt runtime is not available on this host: {exc}", allow_module_level=True)

from gold_intelligence.market_data.models import Timeframe
from gold_intelligence.ui.main_window import TradingDashboard
from gold_intelligence.storage.sqlite_repository import SQLiteCandleRepository
from gold_intelligence.market_data.models import Candle, Tick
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


# pytest-qt is deliberately not required; provide a QApplication fixture.
import pytest

@pytest.fixture(scope="session")
def qt_app():
    return QApplication.instance() or QApplication([])
