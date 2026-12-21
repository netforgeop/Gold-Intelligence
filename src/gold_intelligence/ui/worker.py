"""MT5 polling worker. All provider, persistence, and analytical work runs in its QThread."""
from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta, timezone
import time

from PySide6.QtCore import QObject, QTimer, Signal, Slot

from gold_intelligence.analysis.dashboard_service import (
    analyze_dashboard_snapshot, run_dashboard_backtest,
)
from gold_intelligence.analysis.multi_timeframe import MultiTimeframeConfig
from gold_intelligence.analysis.scenarios import ScenarioConfig
from gold_intelligence.market_data.models import Candle, MarketState, Timeframe, Tick
from gold_intelligence.market_data.provider import MarketDataProvider
from gold_intelligence.services.ai_advisor import AdvisorResult, CloudAdvisor
from gold_intelligence.services.enrichment import (
    EnrichmentUpdate, align_advisor_with_setup, build_technical_snapshot,
)
from gold_intelligence.services.news_calendar import CalendarResult, FinnhubCalendar
from gold_intelligence.storage.sqlite_repository import CandleRepository


class MarketWorker(QObject):
    candles_ready = Signal(object, str)
    tick_ready = Signal(object, str)
    candle_update = Signal(object, str)
    status_changed = Signal(str, str)
    timeframe_changed = Signal(str)
    analysis_ready = Signal(object)
    enrichment_ready = Signal(object)
    finished = Signal()

    def __init__(self, provider: MarketDataProvider, repository: CandleRepository,
                 symbol: str = "XAUUSD", poll_interval_ms: int = 2000,
                 history_count: int = 500, stale_after_seconds: int = 30,
                 advisor: CloudAdvisor | None = None, calendar: FinnhubCalendar | None = None,
                 enrichment_interval_seconds: float = 300.0) -> None:
        super().__init__()
        self.provider = provider
        self.repository = repository
        self.symbol = symbol
        self.poll_interval_ms = max(1000, poll_interval_ms)
        self.history_count = history_count
        self.stale_after_seconds = stale_after_seconds
        self.timeframe = Timeframe.M1
        self._timer: QTimer | None = None
        self._stopping = False
        self._analysis_config = MultiTimeframeConfig()
        self._last_spread: float | None = None
        self._last_tick: Tick | None = None
        self._backtest_cache_key: tuple | None = None
        self._backtest_report = None
        self._backtest_note: str | None = None
        self._advisor = advisor if advisor is not None else CloudAdvisor()
        self._calendar = calendar if calendar is not None else FinnhubCalendar()
        self.enrichment_interval_seconds = max(0.0, float(enrichment_interval_seconds))
        self._enrichment_key: tuple | None = None
        self._enrichment_last = 0.0

    @Slot()
    def start(self) -> None:
        self._timer = QTimer(self)
        self._timer.setInterval(self.poll_interval_ms)
        self._timer.timeout.connect(self.poll_once)
        self._load_history()
        self.poll_once()
        self._timer.start()

    @Slot(str)
    def set_timeframe(self, value: str) -> None:
        try:
            timeframe = Timeframe(value)
        except ValueError:
            return
        if timeframe == self.timeframe:
            return
        self.timeframe = timeframe
        self.timeframe_changed.emit(value)
        self._load_history()
        self._publish_analysis()

    @Slot()
    def poll_once(self) -> None:
        if self._stopping:
            return
        try:
            if not self.provider.is_connected():
                self.status_changed.emit(MarketState.DISCONNECTED.value, "Connecting to MetaTrader 5")
                self.provider.connect()
                self.status_changed.emit(MarketState.HISTORICAL.value, "MT5 connected; loading broker history")
                self._load_history()
            tick = self.provider.get_tick(self.symbol)
            self._last_tick = tick
            spread = tick.ask - tick.bid
            self._last_spread = spread if spread > 0 else None
            age = max(0.0, (datetime.now(timezone.utc) - tick.source_timestamp).total_seconds())
            state = MarketState.LIVE if age <= self.stale_after_seconds else MarketState.DELAYED
            detail = "Fresh broker tick" if state is MarketState.LIVE else f"Last broker tick {int(age)}s old; market may be closed"
            self.tick_ready.emit(tick, state.value)
            self.status_changed.emit(state.value, detail)
            candles = self.provider.get_candles(self.symbol, self.timeframe, 3)
            if candles:
                self.repository.save_candles(candles)
                self.candle_update.emit(candles[-1], state.value)
            self._publish_analysis()
        except Exception as exc:
            self.status_changed.emit(MarketState.DISCONNECTED.value, str(exc))
            try:
                self.provider.disconnect()
            except Exception:
                pass

    @Slot()
    def stop(self) -> None:
        self._stopping = True
        if self._timer is not None:
            self._timer.stop()
        try:
            self.provider.disconnect()
        finally:
            self.finished.emit()

    def _load_history(self) -> None:
        try:
            cached = self.repository.get_candles(self.symbol, self.timeframe, self.history_count)
            if cached:
                self.candles_ready.emit(cached, MarketState.HISTORICAL.value)
            if not self.provider.is_connected():
                self.provider.connect()
            self._refresh_analysis_history()
            candles = self.provider.get_candles(self.symbol, self.timeframe, self.history_count)
            history = [Candle(c.symbol, c.timeframe, c.timestamp, c.open, c.high, c.low, c.close,
                              c.tick_volume, c.provider, MarketState.HISTORICAL) for c in candles]
            self.repository.save_candles(history)
            self.candles_ready.emit(history, MarketState.HISTORICAL.value)
            self.status_changed.emit(MarketState.HISTORICAL.value, "Broker history loaded")
        except Exception as exc:
            self.status_changed.emit(MarketState.DISCONNECTED.value, str(exc))

    def _refresh_analysis_history(self) -> None:
        """Cache fresh broker candles for every analysis timeframe, not only the visible one."""
        for timeframe in self._analysis_config.timeframes:
            if timeframe is self.timeframe:
                continue
            try:
                candles = self.provider.get_candles(self.symbol, timeframe, self.history_count)
                if not candles:
                    continue
                self.repository.save_candles([
                    Candle(c.symbol, c.timeframe, c.timestamp, c.open, c.high, c.low, c.close,
                           c.tick_volume, c.provider, MarketState.HISTORICAL) for c in candles
                ])
            except Exception:
                continue

    def _publish_analysis(self) -> None:
        if self._stopping:
            return
        data: dict[Timeframe, list[Candle]] = {}
        for timeframe in self._analysis_config.timeframes:
            try:
                data[timeframe] = self.repository.get_candles(self.symbol, timeframe, self.history_count)
            except Exception:
                data[timeframe] = []
        try:
            scenario_config = ScenarioConfig(self.timeframe)
            tick = self._last_tick
            snapshot = analyze_dashboard_snapshot(
                data, symbol=self.symbol, as_of=datetime.now(timezone.utc),
                analysis_config=self._analysis_config,
                scenario_config=scenario_config,
                include_backtest=False,
                spread_price_units=self._last_spread,
                bid=tick.bid if tick is not None else None,
                ask=tick.ask if tick is not None else None,
            )
            snapshot = self._attach_backtest(snapshot, data, scenario_config)
            self.analysis_ready.emit(snapshot)
            self._publish_enrichment(snapshot)
        except Exception as exc:
            self.status_changed.emit(MarketState.HISTORICAL.value, f"Analysis unavailable: {exc}")

    def _publish_enrichment(self, snapshot) -> None:
        """Fetch optional AI commentary and economic calendar in the worker thread."""
        if self._stopping:
            return
        report = snapshot.report
        summary = report.summary
        key = (
            snapshot.decision_timeframe.value,
            tuple(
                (
                    item.timeframe.value,
                    item.latest_candle_timestamp.isoformat() if item.latest_candle_timestamp else None,
                    item.availability.value,
                    item.freshness.value,
                )
                for item in report.timeframes
            ),
            summary.state.value,
            summary.confluence_score,
            tuple((scenario.kind.value, scenario.status.value, scenario.risk_reward)
                  for scenario in snapshot.scenarios),
            getattr(snapshot.trade_setup, "action", None),
            getattr(snapshot.trade_setup, "entry_price", None),
            getattr(snapshot.trade_setup, "stop_loss", None),
            getattr(snapshot.trade_setup, "risk_reward", None),
        )
        now = time.monotonic()
        timeframe_changed = self._enrichment_key is None or key[0] != self._enrichment_key[0]
        if not timeframe_changed and now - self._enrichment_last < self.enrichment_interval_seconds:
            return
        calculated = datetime.now(timezone.utc)
        today = calculated.date()
        try:
            calendar_result = self._calendar.fetch(today, today + timedelta(days=7), now=calculated)
        except Exception as exc:
            calendar_result = CalendarResult(False, (), None, True,
                                             f"News calendar unavailable: {type(exc).__name__}.")
        try:
            events = calendar_result.events if calendar_result.available else ()
            payload = build_technical_snapshot(snapshot, events=events)
            advisor_result = self._advisor.explain(technical_snapshot=payload)
            advisor_result = align_advisor_with_setup(advisor_result, snapshot.trade_setup)
        except Exception as exc:
            advisor_result = AdvisorResult(False, None, (), f"AI enrichment unavailable: {type(exc).__name__}.")
        self._enrichment_key = key
        self._enrichment_last = time.monotonic()
        self.enrichment_ready.emit(EnrichmentUpdate(
            report.symbol, snapshot.decision_timeframe, calculated, advisor_result, calendar_result,
        ))

    def _attach_backtest(self, snapshot, data, scenario_config: ScenarioConfig):
        spread_key = None if self._last_spread is None else round(self._last_spread, 8)
        key = (
            self.timeframe.value,
            tuple(
                (
                    timeframe.value,
                    len(data.get(timeframe, ())),
                    data[timeframe][-1].timestamp.isoformat() if data.get(timeframe) else None,
                )
                for timeframe in self._analysis_config.timeframes
            ),
            spread_key,
        )
        if key != self._backtest_cache_key:
            report, note = run_dashboard_backtest(
                data, symbol=self.symbol, as_of=snapshot.report.as_of,
                scenario_config=scenario_config, spread_price_units=self._last_spread,
            )
            self._backtest_cache_key = key
            self._backtest_report = report
            self._backtest_note = note
        return replace(
            snapshot, backtest=self._backtest_report, backtest_note=self._backtest_note,
            backtest_spread_price_units=self._last_spread,
        )
