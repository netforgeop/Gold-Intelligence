"""Dark trading dashboard window and Qt WebChannel bridge."""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

from PySide6.QtCore import QObject, QThread, QUrl, Qt, Signal, Slot
from PySide6.QtGui import QCloseEvent
from PySide6.QtWidgets import (QComboBox, QFrame, QHBoxLayout, QLabel, QMainWindow,
                               QPushButton, QVBoxLayout, QWidget)
from PySide6.QtWebChannel import QWebChannel
from PySide6.QtWebEngineWidgets import QWebEngineView

from gold_intelligence.config import Settings
from gold_intelligence.analysis.dashboard_service import DashboardAnalysis
from gold_intelligence.market_data.models import Candle, MarketState, Tick, Timeframe
from gold_intelligence.market_data.provider import MT5Provider
from gold_intelligence.storage.sqlite_repository import SQLiteCandleRepository
from gold_intelligence.ui.worker import MarketWorker


class MarketBridge(QObject):
    timeframeRequested = Signal(str)
    statusChanged = Signal(str)

    @Slot(str)
    def requestTimeframe(self, timeframe: str) -> None:
        if timeframe in {tf.value for tf in Timeframe}:
            self.timeframeRequested.emit(timeframe)


class TradingDashboard(QMainWindow):
    def __init__(self, provider=None, repository=None) -> None:
        super().__init__()
        self.setWindowTitle("Gold Intelligence | XAUUSD")
        self.resize(1440, 900)
        settings = Settings.from_env()
        self.repository = repository or SQLiteCandleRepository(settings.database_path)
        self.provider = provider or MT5Provider(settings.mt5_terminal_path)
        self.current_timeframe = Timeframe.M1
        self.feed_state = MarketState.DISCONNECTED.value
        self._build_ui()
        self._setup_worker()

    def _build_ui(self) -> None:
        root = QWidget()
        root.setObjectName("root")
        shell = QHBoxLayout(root)
        shell.setContentsMargins(0, 0, 0, 0)
        shell.setSpacing(0)
        sidebar = QFrame(); sidebar.setObjectName("sidebar"); sidebar.setFixedWidth(76)
        side = QVBoxLayout(sidebar); side.setContentsMargins(12, 20, 12, 16); side.setSpacing(18)
        brand = QLabel("GI"); brand.setObjectName("brand"); brand.setAlignment(Qt.AlignmentFlag.AlignCenter); side.addWidget(brand)
        for text, active in (("◈", True), ("⌁", False), ("▤", False), ("⚙", False)):
            btn = QPushButton(text); btn.setObjectName("navActive" if active else "navButton"); btn.setFixedSize(48, 46); side.addWidget(btn)
        side.addStretch(); shell.addWidget(sidebar)

        center = QWidget(); center_layout = QVBoxLayout(center); center_layout.setContentsMargins(0, 0, 0, 0); center_layout.setSpacing(0)
        header = QFrame(); header.setObjectName("header"); header.setFixedHeight(76)
        h = QHBoxLayout(header); h.setContentsMargins(24, 12, 24, 12)
        title = QLabel("XAUUSD"); title.setObjectName("symbolTitle"); h.addWidget(title)
        subtitle = QLabel("Gold / US Dollar  ·  SPOT"); subtitle.setObjectName("muted"); h.addWidget(subtitle)
        h.addStretch()
        self.bid_label = self._metric("BID", "—")
        self.ask_label = self._metric("ASK", "—")
        self.spread_label = self._metric("SPREAD", "—")
        for metric in (self.bid_label, self.ask_label, self.spread_label): h.addWidget(metric)
        center_layout.addWidget(header)

        chart_area = QWidget(); chart_layout = QVBoxLayout(chart_area); chart_layout.setContentsMargins(18, 14, 18, 8); chart_layout.setSpacing(12)
        controls = QHBoxLayout(); cap = QLabel("PRICE ACTION"); cap.setObjectName("sectionTitle"); controls.addWidget(cap); controls.addSpacing(20)
        self.tf_buttons = {}
        for tf in Timeframe:
            b = QPushButton(tf.value); b.setCheckable(True); b.setObjectName("timeframe"); b.setChecked(tf is Timeframe.M1)
            b.clicked.connect(lambda checked=False, value=tf.value: self._choose_timeframe(value))
            controls.addWidget(b); self.tf_buttons[tf] = b
        controls.addStretch()
        self.chart_status = QLabel("MT5 HISTORY · DISCONNECTED · M1"); self.chart_status.setObjectName("muted"); controls.addWidget(self.chart_status)
        chart_layout.addLayout(controls)
        self.chart = QWebEngineView(); self.chart.setObjectName("chartView"); self.chart.setMinimumHeight(360)
        self._chart_loaded = False
        self._pending_js: list[str] = []
        self.chart.loadFinished.connect(self._on_chart_loaded)
        self.channel = QWebChannel(self.chart.page()); self.bridge = MarketBridge(); self.channel.registerObject("marketBridge", self.bridge); self.chart.page().setWebChannel(self.channel)
        page = Path(__file__).with_name("chart.html")
        self.chart.setHtml(page.read_text(encoding="utf-8"), QUrl.fromLocalFile(str(page.parent) + "/"))
        self.bridge.timeframeRequested.connect(self._choose_timeframe)
        chart_layout.addWidget(self.chart, 1)
        center_layout.addWidget(chart_area, 1)
        shell.addWidget(center, 1)

        panel = QFrame(); panel.setObjectName("rightPanel"); panel.setFixedWidth(270)
        panel_layout = QVBoxLayout(panel); panel_layout.setContentsMargins(20, 24, 18, 20); panel_layout.setSpacing(18)
        panel_title = QLabel("MARKET DETAILS"); panel_title.setObjectName("sectionTitle"); panel_layout.addWidget(panel_title)
        self.market_state = self._detail(panel_layout, "DATA STATE", "DISCONNECTED")
        self.timeframe_detail = self._detail(panel_layout, "TIMEFRAME", "M1")
        self.tick_time = self._detail(panel_layout, "LAST TICK (UTC)", "—")
        self.candle_detail = self._detail(panel_layout, "CURRENT CANDLE", "Waiting for history")
        panel_layout.addWidget(self._divider())
        analysis_header = QLabel("MULTI-TIMEFRAME ANALYSIS"); analysis_header.setObjectName("sectionTitle"); panel_layout.addWidget(analysis_header)
        self.analysis_summary = QLabel("Waiting for source broker history"); self.analysis_summary.setObjectName("detailValue"); self.analysis_summary.setWordWrap(True); panel_layout.addWidget(self.analysis_summary)
        self.analysis_freshness = QLabel("—"); self.analysis_freshness.setObjectName("muted"); self.analysis_freshness.setWordWrap(True); panel_layout.addWidget(self.analysis_freshness)
        panel_layout.addWidget(self._divider())
        scenarios_header = QLabel("SCENARIOS · ANALYTICAL ONLY"); scenarios_header.setObjectName("sectionTitle"); panel_layout.addWidget(scenarios_header)
        self.scenario_summary = QLabel("Waiting for analysis"); self.scenario_summary.setObjectName("detailValue"); self.scenario_summary.setWordWrap(True); panel_layout.addWidget(self.scenario_summary)
        self.scenario_evidence = QLabel("No analysis evidence yet"); self.scenario_evidence.setObjectName("muted"); self.scenario_evidence.setWordWrap(True); panel_layout.addWidget(self.scenario_evidence)
        panel_layout.addWidget(self._divider())
        mkt = QLabel("SESSION"); mkt.setObjectName("sectionTitle"); panel_layout.addWidget(mkt)
        self.session_label = QLabel("Awaiting broker status"); self.session_label.setWordWrap(True); self.session_label.setObjectName("muted"); panel_layout.addWidget(self.session_label)
        note = QLabel("Prices and candles are sourced only from the connected MetaTrader 5 terminal. Historical data is not represented as a live quote."); note.setWordWrap(True); note.setObjectName("helpText"); panel_layout.addWidget(note)
        panel_layout.addStretch(); shell.addWidget(panel)

        status = QFrame(); status.setObjectName("statusBar"); status.setFixedHeight(34)
        self.status_text = QLabel("●  DISCONNECTED  ·  Connecting to broker…"); self.status_text.setObjectName("statusText")
        status_layout = QHBoxLayout(status); status_layout.setContentsMargins(20, 0, 20, 0); status_layout.addWidget(self.status_text); status_layout.addStretch()
        utc = QLabel("TIMES UTC"); utc.setObjectName("muted"); status_layout.addWidget(utc)
        center_layout.addWidget(status)
        self.setCentralWidget(root)
        self.setStyleSheet("""
            QWidget#root{background:#0b1118;color:#dbe4ee;font-family:'Segoe UI',Arial;font-size:13px}
            QFrame#sidebar{background:#0e151e;border-right:1px solid #1d2935} QLabel#brand{background:#d7a84b;color:#15191e;font-weight:800;font-size:17px;border-radius:12px;min-height:44px}
            QPushButton#navButton,QPushButton#navActive{background:transparent;color:#738397;border:0;border-radius:10px;font-size:20px} QPushButton#navActive{background:#172535;color:#e6b957}
            QFrame#header{background:#101821;border-bottom:1px solid #1e2a36} QLabel#symbolTitle{font-size:21px;font-weight:700;color:#f3f6fa} QLabel#muted{color:#8190a2} QLabel#sectionTitle{font-size:11px;letter-spacing:1.1px;font-weight:700;color:#8d9aab}
            QPushButton#timeframe{background:transparent;color:#8492a3;border:0;padding:7px 10px;border-radius:6px;font-weight:600} QPushButton#timeframe:checked{background:#1d2a38;color:#f0c466}
            QWebEngineView#chartView{background:#0b1118;border:1px solid #1c2935;border-radius:7px}
            QFrame#rightPanel{background:#101821;border-left:1px solid #1d2935} QLabel#detailValue{font-size:15px;font-weight:600;color:#e3eaf2} QLabel#detailLabel{font-size:10px;color:#78899c;letter-spacing:.8px} QLabel#helpText{font-size:11px;line-height:1.4;color:#647487} QFrame#divider{background:#24313e;max-height:1px}
            QFrame#statusBar{background:#0e151e;border-top:1px solid #1d2935} QLabel#statusText{font-size:11px;color:#a2afbd}
        """)

    def _metric(self, label: str, value: str) -> QWidget:
        w = QWidget(); layout = QVBoxLayout(w); layout.setContentsMargins(12, 0, 12, 0); layout.setSpacing(2)
        top = QLabel(label); top.setObjectName("detailLabel"); val = QLabel(value); val.setObjectName("detailValue"); layout.addWidget(top); layout.addWidget(val); w.value_label = val
        return w

    def _detail(self, layout, label: str, value: str) -> QLabel:
        label_widget = QLabel(label); label_widget.setObjectName("detailLabel"); value_widget = QLabel(value); value_widget.setObjectName("detailValue"); value_widget.setWordWrap(True)
        layout.addWidget(label_widget); layout.addWidget(value_widget); setattr(self, label.lower().replace(" ", "_").replace("(", "").replace(")", ""), value_widget)
        return value_widget

    @staticmethod
    def _divider() -> QFrame:
        line = QFrame(); line.setObjectName("divider"); return line

    def _setup_worker(self) -> None:
        self.thread = QThread(self)
        self.worker = MarketWorker(self.provider, self.repository)
        self.worker.moveToThread(self.thread)
        self.thread.started.connect(self.worker.start)
        self.worker.candles_ready.connect(self._on_candles)
        self.worker.candle_update.connect(self._on_candle_update)
        self.worker.tick_ready.connect(self._on_tick)
        self.worker.status_changed.connect(self._on_status)
        self.worker.analysis_ready.connect(self._on_analysis)
        self.worker.finished.connect(self.thread.quit)
        self.worker.timeframe_changed.connect(lambda tf: setattr(self, "current_timeframe", Timeframe(tf)))
        self.thread.start()

    def _choose_timeframe(self, value: str) -> None:
        try: tf = Timeframe(value)
        except ValueError: return
        self.current_timeframe = tf
        self.timeframe_detail.setText(tf.value)
        for key, button in self.tf_buttons.items(): button.setChecked(key is tf)
        self._update_chart_status()
        self._invoke_worker_timeframe(value)

    def _invoke_worker_timeframe(self, value: str) -> None:
        from PySide6.QtCore import QMetaObject, Qt, Q_ARG
        QMetaObject.invokeMethod(self.worker, "set_timeframe", Qt.ConnectionType.QueuedConnection, Q_ARG(str, value))

    def _on_candles(self, candles: list[Candle], source_state: str) -> None:
        if not candles: return
        rows = [self._serialize_candle(c) for c in candles]
        payload = json.dumps(rows)
        state = source_state if source_state in {s.value for s in MarketState} else MarketState.HISTORICAL.value
        self._run_chart_js(f"window.setCandles({payload},{json.dumps(state)})")
        last = candles[-1]
        self.candle_detail.setText(f"O {last.open:.2f}   H {last.high:.2f}\nL {last.low:.2f}   C {last.close:.2f}")
        self._update_chart_status()

    def _on_candle_update(self, candle: Candle, state: str) -> None:
        self._run_chart_js(f"window.updateCandle({json.dumps(self._serialize_candle(candle))},{json.dumps(state)})")
        self.candle_detail.setText(f"O {candle.open:.2f}   H {candle.high:.2f}\nL {candle.low:.2f}   C {candle.close:.2f}")

    def _on_analysis(self, snapshot: DashboardAnalysis) -> None:
        if not isinstance(snapshot, DashboardAnalysis):
            return
        report = snapshot.report
        self.analysis_summary.setText(f"{report.summary.state.value} · evidence balance {report.summary.confluence_score:+.2f}")
        lines = []
        for item in report.timeframes:
            close = f"{item.latest_close:.2f}" if item.latest_close is not None else "—"
            lines.append(f"{item.timeframe.value}: {item.availability.value}/{item.freshness.value} · close {close}")
        self.analysis_freshness.setText("\n".join(lines) + f"\nAs of {report.as_of.strftime('%Y-%m-%d %H:%M UTC')}")
        scenario_lines = []
        evidence_lines = []
        for scenario in snapshot.scenarios:
            entry = (f"{scenario.entry_reference.low:.2f}–{scenario.entry_reference.high:.2f}"
                     if scenario.entry_reference else "not available")
            stop = (f"{scenario.stop_loss_reference.low:.2f}–{scenario.stop_loss_reference.high:.2f}"
                    if scenario.stop_loss_reference else "not available")
            targets = ", ".join(f"{ref.low:.2f}–{ref.high:.2f}" for ref in scenario.target_references) or "none"
            rr = f"{scenario.risk_reward:.2f}" if scenario.risk_reward is not None else "not calculated"
            scenario_lines.append(f"{scenario.kind.value} · {scenario.status.value}\nEntry/watch: {entry} · SL: {stop} · TP: {targets} · planned R:R {rr}")
            evidence_lines.append(f"{scenario.kind.value}: {scenario.rationale} Evidence {', '.join(scenario.supporting_evidence_ids) or 'none'}; conflicts {', '.join(scenario.conflicting_evidence_ids) or 'none'}. " + ("; ".join(scenario.failure_reasons) if scenario.failure_reasons else ""))
        self.scenario_summary.setText("\n\n".join(scenario_lines) + "\n\nAnalytical scenarios only; not a recommendation or trade instruction.")
        self.scenario_evidence.setText("\n".join(evidence_lines))
        chart_levels = []
        for scenario in snapshot.scenarios:
            if scenario.entry_reference:
                chart_levels.append({"price": (scenario.entry_reference.low + scenario.entry_reference.high) / 2, "title": f"{scenario.kind.value} ENTRY/WATCH"})
            if scenario.stop_loss_reference:
                price = scenario.stop_loss_reference.high if scenario.direction.value == "BULLISH" else scenario.stop_loss_reference.low
                chart_levels.append({"price": price, "title": f"{scenario.kind.value} INVALIDATION"})
            if scenario.target_references:
                ref = scenario.target_references[0]
                chart_levels.append({"price": (ref.low + ref.high) / 2, "title": f"{scenario.kind.value} TARGET"})
        self._run_chart_js(f"window.setAnalysisLevels({json.dumps(chart_levels)})")

    def _on_tick(self, tick: Tick, state: str) -> None:
        self.bid_label.value_label.setText(f"{tick.bid:.2f}")
        self.ask_label.value_label.setText(f"{tick.ask:.2f}")
        self.spread_label.value_label.setText(f"{tick.ask - tick.bid:.2f}")
        self.tick_time.setText(tick.source_timestamp.strftime("%Y-%m-%d %H:%M:%S"))
        self.session_label.setText("Market open · receiving fresh broker ticks" if state == MarketState.LIVE.value else "Market closed or feed delayed · showing broker history")

    def _update_chart_status(self) -> None:
        context = "MT5 HISTORY + LIVE BAR" if self.feed_state == MarketState.LIVE.value else "MT5 HISTORY"
        self.chart_status.setText(f"{context} · {self.feed_state} · {self.current_timeframe.value}")

    def _on_status(self, state: str, detail: str) -> None:
        if state in {market_state.value for market_state in MarketState}:
            self.feed_state = state
        self._update_chart_status()
        self.market_state.setText(state)
        self.status_text.setText(f"●  {state}  ·  {detail}")
        self.bridge.statusChanged.emit(state + " · " + detail)
        self._run_chart_js(f"window.setChartState({json.dumps(state + ' · ' + detail)})")
        if state == MarketState.DISCONNECTED.value:
            self.session_label.setText("MT5 unavailable · automatic reconnect will retry")

    def _on_chart_loaded(self, ok: bool) -> None:
        self._chart_loaded = ok
        if ok:
            pending, self._pending_js = self._pending_js, []
            for script in pending:
                self.chart.page().runJavaScript(script)

    def _run_chart_js(self, script: str) -> None:
        if self._chart_loaded:
            self.chart.page().runJavaScript(script)
        else:
            self._pending_js.append(script)

    def _serialize_candle(self, c: Candle) -> dict:
        return {"timestamp": c.timestamp.astimezone(timezone.utc).isoformat(), "open": c.open,
                "high": c.high, "low": c.low, "close": c.close, "tick_volume": c.tick_volume}

    def closeEvent(self, event: QCloseEvent) -> None:
        if self.thread.isRunning():
            from PySide6.QtCore import QMetaObject, Qt
            QMetaObject.invokeMethod(self.worker, "stop", Qt.ConnectionType.QueuedConnection)
            self.thread.wait(5000)
            if self.thread.isRunning():
                self.thread.quit()
                self.thread.wait(1000)
        event.accept()
