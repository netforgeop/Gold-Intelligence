"""MT5 polling worker. All provider, persistence, and analytical work runs in its QThread."""
from __future__ import annotations

from datetime import datetime, timezone

from PySide6.QtCore import QObject, QTimer, Signal, Slot

from gold_intelligence.analysis.dashboard_service import analyze_dashboard_snapshot
from gold_intelligence.analysis.multi_timeframe import MultiTimeframeConfig
from gold_intelligence.analysis.scenarios import ScenarioConfig
from gold_intelligence.market_data.models import Candle, MarketState, Timeframe, Tick
from gold_intelligence.market_data.provider import MarketDataProvider
from gold_intelligence.storage.sqlite_repository import CandleRepository


class MarketWorker(QObject):
    candles_ready = Signal(object, str)
    tick_ready = Signal(object, str)
    candle_update = Signal(object, str)
    status_changed = Signal(str, str)
    timeframe_changed = Signal(str)
    analysis_ready = Signal(object)
    finished = Signal()

    def __init__(self, provider: MarketDataProvider, repository: CandleRepository,
                 symbol: str = "XAUUSD", poll_interval_ms: int = 2000,
                 history_count: int = 500, stale_after_seconds: int = 30) -> None:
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
            candles = self.provider.get_candles(self.symbol, self.timeframe, self.history_count)
            history = [Candle(c.symbol, c.timeframe, c.timestamp, c.open, c.high, c.low, c.close,
                              c.tick_volume, c.provider, MarketState.HISTORICAL) for c in candles]
            self.repository.save_candles(history)
            self.candles_ready.emit(history, MarketState.HISTORICAL.value)
            self.status_changed.emit(MarketState.HISTORICAL.value, "Broker history loaded")
        except Exception as exc:
            self.status_changed.emit(MarketState.DISCONNECTED.value, str(exc))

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
            snapshot = analyze_dashboard_snapshot(
                data, symbol=self.symbol, as_of=datetime.now(timezone.utc),
                analysis_config=self._analysis_config,
                scenario_config=ScenarioConfig(self.timeframe),
            )
            self.analysis_ready.emit(snapshot)
        except Exception as exc:
            self.status_changed.emit(MarketState.HISTORICAL.value, f"Analysis unavailable: {exc}")
