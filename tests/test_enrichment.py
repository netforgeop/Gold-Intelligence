"""Tests for optional AI commentary and economic calendar integration."""
from datetime import datetime, timedelta, timezone
import json

import pytest

from gold_intelligence.analysis.dashboard_service import analyze_dashboard_snapshot
from gold_intelligence.analysis.multi_timeframe import MultiTimeframeConfig
from gold_intelligence.analysis.scenarios import ScenarioConfig
from gold_intelligence.market_data.models import Candle, Timeframe
from gold_intelligence.services.ai_advisor import AdvisorResult
from gold_intelligence.services.enrichment import EnrichmentUpdate, build_technical_snapshot
from gold_intelligence.services.news_calendar import CalendarResult, EconomicEvent
from gold_intelligence.ui.worker import MarketWorker

START = datetime(2026, 1, 1, tzinfo=timezone.utc)


def test_build_technical_snapshot_is_bounded_and_contains_deterministic_evidence():
    candles = []
    price = 2000.0
    for index in range(80):
        close = price + (0.2 if index % 7 < 4 else -0.15)
        open_ = price
        candles.append(Candle(
            "XAUUSD", Timeframe.M15, START + timedelta(minutes=15 * index),
            open_, max(open_, close) + 0.2, min(open_, close) - 0.2, close, 10,
            provider="synthetic",
        ))
        price = close
    as_of = candles[-1].timestamp + timedelta(minutes=15)
    snapshot = analyze_dashboard_snapshot(
        {Timeframe.M15: candles}, symbol="XAUUSD", as_of=as_of,
        analysis_config=MultiTimeframeConfig(timeframes=(Timeframe.M15,)),
        scenario_config=ScenarioConfig(Timeframe.M15), spread_price_units=0.2,
    )
    payload = build_technical_snapshot(snapshot)
    assert payload["symbol"] == "XAUUSD"
    assert payload["decision_timeframe"] == "M15"
    assert payload["summary"]["state"]
    assert len(payload["timeframes"]) == 1
    assert len(payload["scenarios"]) == 3
    assert payload["backtest"] is not None
    assert payload["backtest"]["hypothetical"] is True
    assert payload["backtest"]["decision_timeframe"] == "M15"
    size = len(json.dumps(payload, separators=(",", ":")))
    assert size <= 50_000
    text = json.dumps(payload)
    assert "API_KEY" not in text and "password" not in text.lower()
    assert "never invent" in payload["instructions"]
    assert "trade_setup.action" in payload["instructions"]
    assert payload["recommended_action"] == payload["trade_setup"]["action"]
    assert payload["trade_setup"]["action"] in {"BUY", "SELL", "WAIT"}
    assert {"action", "valid", "entry_type", "targets", "reasons", "explanation_fa"} <= set(payload["trade_setup"])
    assert len(payload["strategies"]) == 7
    assert payload["strategy_consensus"]["direction"] in {"BULLISH", "BEARISH", "NEUTRAL"}
    assert payload["market_regime"]["primary"]
    assert payload["current_price"] is not None
    event = EconomicEvent("US CPI", "USD", "high", as_of, None, "2.9", "2.8",
                          "Finnhub economic calendar", as_of)
    with_events = build_technical_snapshot(snapshot, events=(event,))
    assert with_events["upcoming_events"] == [{
        "event": "US CPI", "currency": "USD", "impact": "high",
        "time_utc": as_of.isoformat(), "actual": None, "forecast": "2.9", "previous": "2.8",
    }]


try:
    from PySide6.QtCore import QEventLoop, QTimer
    from PySide6.QtWidgets import QApplication
except (ImportError, OSError) as exc:
    QApplication = None
    QT_IMPORT_ERROR = exc
else:
    QT_IMPORT_ERROR = None


@pytest.fixture(scope="module")
def qt_app():
    if QApplication is None:
        pytest.skip(f"Qt runtime is not available on this host: {QT_IMPORT_ERROR}")
    return QApplication.instance() or QApplication([])


class DummyProvider:
    pass


class DummyRepository:
    pass


class FakeAdvisor:
    def __init__(self):
        self.calls = []
        self.thread_names = set()

    def explain(self, *, technical_snapshot):
        import threading
        self.thread_names.add(threading.current_thread().name)
        self.calls.append(technical_snapshot)
        action = technical_snapshot.get("trade_setup", {}).get("action")
        return AdvisorResult(True, "Deterministic mixed evidence summary.", ("Not predictive.",), None, action)


class FakeCalendar:
    def __init__(self):
        self.calls = []

    def fetch(self, start, end, *, now=None):
        timestamp = now or datetime.now(timezone.utc)
        self.calls.append((start, end, timestamp))
        event = EconomicEvent(
            "US CPI", "USD", "high", timestamp, "3.0", "2.9", "2.8",
            "Finnhub economic calendar", timestamp,
        )
        return CalendarResult(True, (event,), timestamp, False)


def _snapshot(timeframe=Timeframe.M15):
    from test_dashboard_ui import make_snapshot
    return make_snapshot(timeframe, count=80)[0]


def test_worker_enrichment_is_cached_per_timeframe_and_emits_results(qt_app):
    advisor = FakeAdvisor()
    calendar = FakeCalendar()
    worker = MarketWorker(
        DummyProvider(), DummyRepository(), advisor=advisor, calendar=calendar,
        enrichment_interval_seconds=60,
    )
    updates = []
    worker.enrichment_ready.connect(updates.append)
    snapshot = _snapshot(Timeframe.M15)
    worker._publish_enrichment(snapshot)
    worker._publish_enrichment(snapshot)
    assert len(advisor.calls) == 1
    assert len(calendar.calls) == 1
    assert len(updates) == 1
    update = updates[0]
    assert update.decision_timeframe is Timeframe.M15
    assert update.advisor.available and "mixed" in update.advisor.summary.lower()
    assert update.advisor.action == advisor.calls[0]["trade_setup"]["action"]
    if update.advisor.action == "WAIT":
        assert update.advisor.entry == "" and update.advisor.stop_loss == "" and update.advisor.take_profit == ""
    assert advisor.calls[0]["upcoming_events"][0]["event"] == "US CPI"
    assert update.calendar.available and update.calendar.events[0].event == "US CPI"
    assert advisor.calls[0]["decision_timeframe"] == "M15"
    # Switching timeframe refreshes immediately even inside the interval.
    worker._publish_enrichment(_snapshot(Timeframe.M1))
    assert len(advisor.calls) == 2
    assert len(updates) == 2


def test_dashboard_displays_ai_and_calendar_or_explicit_unconfigured_messages(qt_app, tmp_path):
    from gold_intelligence.storage.sqlite_repository import SQLiteCandleRepository
    from gold_intelligence.ui.main_window import TradingDashboard
    from test_dashboard_ui import FailingProvider, make_snapshot

    window = TradingDashboard(FailingProvider(), SQLiteCandleRepository(tmp_path / "enrich.db"))
    window.current_timeframe = Timeframe.M15
    now = datetime(2026, 1, 1, 12, 0, tzinfo=timezone.utc)
    try:
        window._on_enrichment(EnrichmentUpdate(
            "XAUUSD", Timeframe.M15, now,
            AdvisorResult(False, None, (), "AI service is not configured."),
            CalendarResult(False, (), None, True, "News calendar is not configured."),
        ))
        ai_text = window.ai_panel.text()
        calendar_text = window.calendar_panel.text()
        assert "AI service is not configured" in ai_text
        assert "GOLD_AI_API_KEY" in ai_text and "GOLD_AI_ENDPOINT" in ai_text
        assert "وابسته نیست" in ai_text
        assert "News calendar is not configured" in calendar_text
        assert "FINNHUB_API_KEY" in calendar_text
        assert "do not depend on the calendar" in calendar_text

        event = EconomicEvent("US CPI", "USD", "high", now, "3.0", "2.9", "2.8",
                              "Finnhub economic calendar", now)
        window._on_enrichment(EnrichmentUpdate(
            "XAUUSD", Timeframe.M15, now,
            AdvisorResult(True, "Evidence is mixed and balanced.", ("Not predictive.",)),
            CalendarResult(True, (event,), now, False),
        ))
        assert "Evidence is mixed and balanced." in window.ai_panel.text()
        assert "نکات احتیاطی: Not predictive." in window.ai_panel.text()
        assert "تضمین سود نیست" in window.ai_panel.text()

        window._on_enrichment(EnrichmentUpdate(
            "XAUUSD", Timeframe.M15, now,
            AdvisorResult(True, "شواهد رو به بالا است.", ("ریسک بازار هست.",), None, "BUY",
                          "3650 - 3652", "3645", "3662", "تا حدود 3662 بالا می‌رود",
                          "خبر مهمی در پیش نیست."),
            CalendarResult(True, (event,), now, False),
        ))
        card = window.ai_panel.text()
        assert "بخر" in card and "الان برای خرید مناسب است" in card
        assert "ورود: 3650 - 3652" in card and "حد ضرر: 3645" in card and "حد سود: 3662" in card
        assert "مقصد قیمت: تا حدود 3662 بالا می‌رود" in card
        assert "اخبار مهم: خبر مهمی در پیش نیست." in card
        assert not window.ai_panel.verdict.isHidden()
        window._on_enrichment(EnrichmentUpdate(
            "XAUUSD", Timeframe.M15, now,
            AdvisorResult(True, "Evidence is mixed and balanced.", ("Not predictive.",)),
            CalendarResult(True, (event,), now, False),
        ))
        assert window.ai_panel.verdict.isHidden()
        assert "US CPI" in window.calendar_panel.text()
        assert "USD" in window.calendar_panel.text() and "high" in window.calendar_panel.text()
        assert "Source: Finnhub economic calendar" in window.calendar_panel.text()

        # Wrong-timeframe enrichment must not overwrite the selected timeframe panel.
        before = window.ai_panel.text()
        window._on_enrichment(EnrichmentUpdate(
            "XAUUSD", Timeframe.M1, now,
            AdvisorResult(True, "WRONG TIMEFRAME", ()),
            CalendarResult(False, (), None, True, "unavailable"),
        ))
        assert window.ai_panel.text() == before

        window._on_enrichment("not an update")
        assert "به‌روزرسانی نامعتبر" in window.ai_panel.text()

        snapshot, _ = make_snapshot(Timeframe.M15, count=80)
        window._on_analysis(snapshot)
        window._set_analysis_unavailable("Analysis unavailable: test")
        assert "هنگام در دسترس نبودن تحلیل" in window.ai_panel.text()
        assert "unavailable while analysis" in window.calendar_panel.text()
    finally:
        window.close()


def test_worker_runs_ai_request_off_gui_thread_and_dashboard_shows_it(qt_app, tmp_path):
    from gold_intelligence.storage.sqlite_repository import SQLiteCandleRepository
    from gold_intelligence.ui.main_window import TradingDashboard
    from test_dashboard_ui import RichFakeProvider

    advisor = FakeAdvisor()
    calendar = FakeCalendar()
    provider = RichFakeProvider(count=80)
    window = TradingDashboard(
        provider, SQLiteCandleRepository(tmp_path / "live_enrich.db"),
        advisor=advisor, calendar=calendar, enrichment_interval_seconds=300,
    )
    window.show()
    import time
    deadline = time.monotonic() + 12.0
    try:
        while time.monotonic() < deadline:
            QApplication.processEvents()
            if ("Deterministic mixed evidence summary." in window.ai_panel.text()
                    and "US CPI" in window.calendar_panel.text()):
                break
            loop = QEventLoop()
            QTimer.singleShot(50, loop.quit)
            loop.exec()
        assert "Deterministic mixed evidence summary." in window.ai_panel.text()
        assert "US CPI" in window.calendar_panel.text()
        assert advisor.thread_names and "MainThread" not in advisor.thread_names
        assert advisor.calls and advisor.calls[0]["decision_timeframe"] == "M1"
        assert window.worker.thread() is not QApplication.instance().thread()
    finally:
        window.close()
