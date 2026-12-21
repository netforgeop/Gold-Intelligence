"""Runtime dashboard regression tests: chart JavaScript, panels, scroll and worker."""
import json
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

try:
    from PySide6.QtCore import QEventLoop, QTimer, Qt
    from PySide6.QtWidgets import QApplication, QScrollArea
except (ImportError, OSError) as exc:
    pytest.skip(f"Qt runtime is not available on this host: {exc}", allow_module_level=True)

from gold_intelligence.analysis.dashboard_service import analyze_dashboard_snapshot
from gold_intelligence.analysis.multi_timeframe import MultiTimeframeConfig
from gold_intelligence.analysis.scenarios import ScenarioConfig
from gold_intelligence.market_data.models import Candle, MarketState, Tick, Timeframe
from gold_intelligence.storage.sqlite_repository import SQLiteCandleRepository
from gold_intelligence.ui.main_window import TradingDashboard


START = datetime(2026, 1, 1, tzinfo=timezone.utc)


class FailingProvider:
    """Provider that keeps the worker quiet so chart/panel tests are deterministic."""

    def __init__(self):
        self.connected = False

    def connect(self):
        raise RuntimeError("test provider unavailable")

    def disconnect(self):
        self.connected = False

    def is_connected(self):
        return False

    def get_tick(self, symbol):
        raise RuntimeError("test provider unavailable")

    def get_candles(self, symbol, timeframe, count):
        raise RuntimeError("test provider unavailable")


class RichFakeProvider:
    """Synchronous provider with fresh synthetic M1 candles for worker tests."""

    def __init__(self, count=320):
        self.connected = False
        self.count = count
        self.thread_names = set()
        self.last_closed = datetime.now(timezone.utc).replace(second=0, microsecond=0) - timedelta(minutes=1)

    def connect(self):
        self.connected = True
        return True

    def disconnect(self):
        self.connected = False

    def is_connected(self):
        return self.connected

    def get_tick(self, symbol):
        now = datetime.now(timezone.utc)
        return Tick(symbol, 2000.0, 2000.2, now, now)

    def get_candles(self, symbol, timeframe, count):
        import threading
        self.thread_names.add(threading.current_thread().name)
        return synthetic_candles(timeframe, self.count, end=self.last_closed)[-count:]


def synthetic_candles(timeframe=Timeframe.M15, count=320, end=None):
    end = end or (START + timedelta(seconds=timeframe.seconds * (count - 1)))
    step = timeframe.seconds
    out = []
    price = 2000.0
    for i in range(count):
        cycle = i % 24
        if cycle < 10:
            open_ = price
            close = price + (0.15 if i % 2 else -0.15)
            high = max(open_, close) + 0.25
            low = min(open_, close) - 0.25
            price = close
        elif cycle < 14:
            open_ = price
            close = price + 1.2
            high = close + 0.2
            low = open_ - 0.2
            price = close
        elif cycle < 18:
            open_ = price
            close = price - 0.5
            high = open_ + 0.3
            low = close - 0.3
            price = close
        else:
            open_ = price
            close = price - 0.15
            high = open_ + 0.25
            low = close - 0.25
            price = close
        if price > 2010:
            price = 2002
        stamp = end - timedelta(seconds=step * (count - 1 - i))
        out.append(Candle("XAUUSD", timeframe, stamp, open_, high, low, close, 10, provider="synthetic"))
    return out


def make_snapshot(timeframe=Timeframe.M15, count=320, *, stale_hours=0.0, spread=0.2, only_timeframe=True):
    candles = synthetic_candles(timeframe, count)
    as_of = candles[-1].timestamp + timedelta(seconds=timeframe.seconds) + timedelta(hours=stale_hours)
    config = MultiTimeframeConfig(timeframes=(timeframe,)) if only_timeframe else MultiTimeframeConfig()
    snapshot = analyze_dashboard_snapshot(
        {timeframe: candles}, symbol="XAUUSD", as_of=as_of,
        analysis_config=config, scenario_config=ScenarioConfig(timeframe),
        spread_price_units=spread,
    )
    return snapshot, candles


def eval_js(view, script, timeout_ms=5000):
    loop = QEventLoop()
    result = {}
    def done(value):
        result["value"] = value
        loop.quit()
    view.page().runJavaScript(script, done)
    QTimer.singleShot(timeout_ms, loop.quit)
    loop.exec()
    return result.get("value")


def wait_for_chart(view, timeout_seconds=8.0):
    deadline = time.monotonic() + timeout_seconds
    probe = (
        "JSON.stringify({ready: typeof window.setCandles === 'function' && "
        "typeof series !== 'undefined' && !!series && typeof bridge !== 'undefined' && !!bridge})"
    )
    while time.monotonic() < deadline:
        raw = eval_js(view, probe, 1000)
        if raw:
            try:
                if json.loads(raw).get("ready"):
                    return True
            except (TypeError, ValueError):
                pass
        time.sleep(0.03)
    return False


@pytest.fixture(scope="module")
def qt_app():
    return QApplication.instance() or QApplication([])


@pytest.fixture(scope="module")
def chart_window(qt_app, tmp_path_factory):
    window = TradingDashboard(FailingProvider(), SQLiteCandleRepository(tmp_path_factory.mktemp("chart") / "chart.db"))
    window.resize(1280, 800)
    window.show()
    assert wait_for_chart(window.chart), "chart page did not initialize"
    yield window
    window.close()


def test_chart_javascript_initializes_lightweight_charts_and_bridge(chart_window):
    raw = eval_js(chart_window.chart, """JSON.stringify({
        lightweight: typeof LightweightCharts === 'object' && typeof LightweightCharts.createChart === 'function',
        chart: typeof chart !== 'undefined' && !!chart && typeof chart.addSeries === 'function',
        series: typeof series !== 'undefined' && !!series && typeof series.data === 'function',
        setCandles: typeof window.setCandles,
        setEmaSeries: typeof window.setEmaSeries,
        setAnalysisLevels: typeof window.setAnalysisLevels,
        setUserZones: typeof window.setUserZones,
        setStructureMarkers: typeof window.setStructureMarkers,
        setChartState: typeof window.setChartState,
        bridge: typeof bridge !== 'undefined' && !!bridge,
        canvases: document.querySelectorAll('canvas').length,
        attribution: (document.querySelector('.attribution') || {}).textContent || ''
    })""")
    data = json.loads(raw)
    assert data["lightweight"] is True
    assert data["chart"] is True
    assert data["series"] is True
    for name in ("setCandles", "setEmaSeries", "setAnalysisLevels", "setUserZones", "setStructureMarkers", "setChartState"):
        assert data[name] == "function", name
    assert data["bridge"] is True
    assert data["canvases"] >= 1
    assert "TradingView Lightweight Charts" in data["attribution"]


def test_chart_html_has_no_literal_newline_escape_in_script():
    html = Path("src/gold_intelligence/ui/chart.html").read_text(encoding="utf-8")
    script = html.split("<script>")[-1]
    assert chr(92) + "n" not in script
    for name in ("setCandles", "setEmaSeries", "setAnalysisLevels", "setUserZones", "setStructureMarkers", "setChartState"):
        assert f"window.{name}=" in script


def test_chart_renders_candles_and_updates_last_candle(chart_window):
    candles = [
        {"timestamp": "2026-01-01T00:00:00+00:00", "open": 2000.0, "high": 2005.0, "low": 1995.0, "close": 2004.0, "tick_volume": 3},
        {"timestamp": "2026-01-01T00:15:00+00:00", "open": 2004.0, "high": 2008.0, "low": 2001.0, "close": 2006.0, "tick_volume": 4},
    ]
    eval_js(chart_window.chart, f"window.setCandles({json.dumps(candles)}, 'HISTORICAL');")
    raw = eval_js(chart_window.chart, """JSON.stringify({
        bars: series.data().length,
        closes: series.data().map(p => p.close),
        times: series.data().map(p => p.time),
        state: document.getElementById('chartState').textContent
    })""")
    data = json.loads(raw)
    assert data["bars"] == 2
    assert data["closes"] == [2004.0, 2006.0]
    assert data["state"] == "HISTORICAL · BROKER DATA"

    update = {"timestamp": "2026-01-01T00:15:00+00:00", "open": 2004.0, "high": 2010.0, "low": 2001.0, "close": 2009.0, "tick_volume": 5}
    eval_js(chart_window.chart, f"window.updateCandle({json.dumps(update)}, 'DELAYED');")
    raw = eval_js(chart_window.chart, """JSON.stringify({
        bars: series.data().length,
        close: series.data()[1].close,
        state: document.getElementById('chartState').textContent
    })""")
    data = json.loads(raw)
    assert data["bars"] == 2
    assert data["close"] == 2009.0
    assert data["state"] == "DELAYED · BROKER DATA"


def test_chart_price_lines_ema_and_markers_update(chart_window):
    candles = [
        {"timestamp": "2026-01-01T00:00:00+00:00", "open": 2000.0, "high": 2005.0, "low": 1995.0, "close": 2004.0},
        {"timestamp": "2026-01-01T00:15:00+00:00", "open": 2004.0, "high": 2008.0, "low": 2001.0, "close": 2006.0},
    ]
    eval_js(chart_window.chart, f"window.setCandles({json.dumps(candles)}, 'DELAYED');")
    rows = [
        {"price": 2001.0, "title": "SUPPORT 2001", "kind": "support"},
        {"price": 2007.0, "title": "RESISTANCE 2007", "kind": "resistance"},
        {"price": 2003.0, "title": "BULLISH ENTRY/WATCH", "kind": "scenario_entry"},
        {"price": 1998.0, "title": "BULLISH INVALIDATION", "kind": "scenario_stop"},
        {"price": 2009.0, "title": "DEVELOPING DEMAND LOW (UNCONFIRMED)", "kind": "zone_developing"},
    ]
    eval_js(chart_window.chart, f"window.setAnalysisLevels({json.dumps(rows)});")
    raw = eval_js(chart_window.chart, """JSON.stringify({
        count: analysisLines.length,
        titles: analysisLines.map(l => l.options().title),
        styles: analysisLines.map(l => l.options().lineStyle)
    })""")
    data = json.loads(raw)
    assert data["count"] == 5
    assert data["titles"] == [row["title"] for row in rows]
    # Confirmed levels, scenario levels and unconfirmed developing zones use different line styles.
    assert len(set(data["styles"])) >= 2

    eval_js(chart_window.chart, """window.setAnalysisLevels([{price: 2002.0, title: 'ZONE LOW (CONFIRMED)', kind: 'zone_confirmed_demand'}]);""")
    raw = eval_js(chart_window.chart, "JSON.stringify({count: analysisLines.length, title: analysisLines[0].options().title})")
    data = json.loads(raw)
    assert data["count"] == 1
    assert data["title"] == "ZONE LOW (CONFIRMED)"
    eval_js(chart_window.chart, "window.setAnalysisLevels([]);")
    assert json.loads(eval_js(chart_window.chart, "JSON.stringify({count: analysisLines.length})"))["count"] == 0

    ema_payload = {
        "EMA20": [{"timestamp": "2026-01-01T00:00:00+00:00", "value": 2002.5},
                  {"timestamp": "2026-01-01T00:15:00+00:00", "value": 2003.5}],
        "EMA50": [{"timestamp": "2026-01-01T00:00:00+00:00", "value": 2001.0}],
        "EMA100": [],
        "EMA200": [],
    }
    eval_js(chart_window.chart, f"window.setEmaSeries({json.dumps(ema_payload)});")
    raw = eval_js(chart_window.chart, """JSON.stringify({
        ema20: emaSeries.EMA20 ? emaSeries.EMA20.data().length : -1,
        ema50: emaSeries.EMA50 ? emaSeries.EMA50.data().length : -1,
        ema100: emaSeries.EMA100 ? emaSeries.EMA100.data().length : -1,
        legend: document.getElementById('legend').textContent
    })""")
    data = json.loads(raw)
    assert data["ema20"] == 2
    assert data["ema50"] == 1
    assert data["ema100"] == -1
    assert "EMA20" in data["legend"] and "EMA50" in data["legend"]
    eval_js(chart_window.chart, "window.setEmaSeries({});")
    raw = eval_js(chart_window.chart, "JSON.stringify({ema20: emaSeries.EMA20.data().length, legend: document.getElementById('legend').textContent})")
    data = json.loads(raw)
    assert data["ema20"] == 0
    assert data["legend"] == ""

    markers = [
        {"timestamp": "2026-01-01T00:15:00+00:00", "position": "belowBar", "shape": "arrowUp", "color": "#21c58b", "text": "BOS ▲"},
        {"timestamp": "2022-01-01T00:00:00+00:00", "position": "aboveBar", "shape": "arrowDown", "color": "#ff5c6c", "text": "CHoCH ▼"},
    ]
    eval_js(chart_window.chart, f"window.setStructureMarkers({json.dumps(markers)});")
    raw = eval_js(chart_window.chart, """JSON.stringify({
        count: structureMarkers.length,
        text: structureMarkers[0] ? structureMarkers[0].text : '',
        plugin: !!markersPlugin
    })""")
    data = json.loads(raw)
    assert data["count"] == 1  # marker without a matching candle is excluded
    assert data["text"] == "BOS ▲"
    assert data["plugin"] is True
    eval_js(chart_window.chart, "window.setStructureMarkers([]);")
    assert json.loads(eval_js(chart_window.chart, "JSON.stringify({count: structureMarkers.length})"))["count"] == 0


def test_gold_map_zones_draw_as_translucent_boxes_and_clear_on_chart(chart_window):
    candles = [
        {"timestamp": "2026-01-01T00:00:00+00:00", "open": 2000.0, "high": 2005.0, "low": 1995.0, "close": 2004.0},
        {"timestamp": "2026-01-01T00:15:00+00:00", "open": 2004.0, "high": 2008.0, "low": 2001.0, "close": 2006.0},
    ]
    eval_js(chart_window.chart, f"window.setCandles({json.dumps(candles)}, 'DELAYED');")
    rows = [
        {"low": 2001.0, "high": 2003.0, "kind": "both", "label": "S/R 2001-2003"},
        {"low": 1998.0, "high": 1999.0, "kind": "support", "label": "S 1998-1999"},
        {"low": 2004.0, "high": 2004.0, "kind": "resistance", "label": "R 2004-2004"},
    ]
    eval_js(chart_window.chart, f"window.setUserZones({json.dumps(rows)}, 0.5);")
    raw = eval_js(chart_window.chart, """JSON.stringify({
        count: userZones.length,
        kinds: userZones.map(z => z.kind),
        labels: userZones.map(z => z.label),
        opacity: userZoneOpacity,
        attached: !!userZonePrimitive
    })""")
    data = json.loads(raw)
    assert data["count"] == 3
    assert data["kinds"] == ["both", "support", "resistance"]
    assert data["labels"] == ["S/R 2001-2003", "S 1998-1999", "R 2004-2004"]
    assert data["opacity"] == 0.5
    assert data["attached"] is True

    # The primitive paints filled rectangles at the zone price range with the requested alpha.
    raw = eval_js(chart_window.chart, """(function(){
        const rects=[];
        const ctx={fillStyle:'',strokeStyle:'',lineWidth:0,font:'',textAlign:'',textBaseline:'',
            save(){},restore(){},
            fillRect(x,y,w,h){rects.push(['fill',Math.round(y*100)/100,Math.round(h*100)/100,this.fillStyle,Math.round(w)]);},
            strokeRect(){},fillText(t){rects.push(['text',t]);}};
        const target={useMediaCoordinateSpace:function(cb){return cb({context:ctx,mediaSize:{width:400,height:300}});}};
        if(userZonePrimitive)userZonePrimitive.paneViews()[0].renderer().draw(target);
        return JSON.stringify(rects);
    })()""")
    rects = json.loads(raw)
    fills = [r for r in rects if r[0] == "fill"]
    texts = [r[1] for r in rects if r[0] == "text"]
    # both zone -> two half boxes (blue lower, red upper), support -> one blue, resistance -> one red
    assert len(fills) == 4
    assert fills[0][3] == "rgba(59,158,255,0.5)"
    assert fills[1][3] == "rgba(255,92,108,0.5)"
    assert fills[2][3] == "rgba(59,158,255,0.5)"
    assert fills[3][3] == "rgba(255,92,108,0.5)"
    assert all(rect[2] > 0 and rect[4] == 400 for rect in fills)
    assert texts == ["S/R 2001-2003", "S 1998-1999", "R 2004-2004"]

    # Analysis overlays refresh on every snapshot and must not remove user zones.
    eval_js(chart_window.chart, "window.setAnalysisLevels([]);")
    raw = eval_js(chart_window.chart, "JSON.stringify({count: userZones.length, attached: !!userZonePrimitive})")
    assert json.loads(raw) == {"count": 3, "attached": True}

    text = "3940 - 3938 🔵🔴\n3848 - 3844 🔵\n"
    assert chart_window._set_gold_map_text(text, opacity=0.3) == 2
    deadline = time.monotonic() + 5.0
    state = {}
    while time.monotonic() < deadline:
        raw = eval_js(chart_window.chart, "JSON.stringify({count: userZones.length, opacity: userZoneOpacity})", 1000)
        if raw:
            state = json.loads(raw)
            if state["count"] == 2:
                break
        time.sleep(0.03)
    assert state == {"count": 2, "opacity": 0.3}
    chart_window._clear_gold_map()
    deadline = time.monotonic() + 5.0
    count = -1
    while time.monotonic() < deadline:
        raw = eval_js(chart_window.chart, "JSON.stringify({count: userZones.length})", 1000)
        if raw:
            count = json.loads(raw)["count"]
            if count == 0:
                break
        time.sleep(0.03)
    assert count == 0


def test_all_analysis_sections_show_source_values(qt_app, tmp_path):
    snapshot, _ = make_snapshot(Timeframe.M15)
    report = snapshot.report
    item = report.for_timeframe(Timeframe.M15)
    window = TradingDashboard(FailingProvider(), SQLiteCandleRepository(tmp_path / "sections.db"))
    window.current_timeframe = Timeframe.M15
    try:
        window._on_analysis(snapshot)
        assert "MIXED" in window.analysis_summary.text()
        assert "+0.00" in window.analysis_summary.text()
        assert "M15: PARTIAL/FRESH" in window.analysis_freshness.text()
        assert report.summary.explanation in window.analysis_explanation.text()

        assert "WATCHLIST" in window.scenario_summary.text()
        watchlist_scenario = next(s for s in snapshot.scenarios if s.risk_reward is not None)
        assert f"Planned R:R: {watchlist_scenario.risk_reward:.2f}" in window.scenario_summary.text()
        assert "Evidence" in window.scenario_evidence.text()
        assert "not a recommendation or trade instruction" in window.scenario_summary.text()

        indicators = window.indicator_panel.text()
        assert "M15 · PARTIAL/FRESH" in indicators
        ema_map = dict(item.ema_values)
        for name in ("EMA20", "EMA50", "EMA100", "EMA200"):
            assert name in indicators
            if ema_map.get(name) is not None:
                assert f"{name}: {ema_map[name]:.2f}" in indicators
        assert f"RSI(14): {item.rsi:.2f}" in indicators
        assert f"ATR(14): {item.atr:.2f}" in indicators

        structure = window.structure_panel.text()
        assert f"bias {item.structure.bias.value}" in structure
        assert "Confirmed swings:" in structure
        for label in ("HH", "HL", "LH", "LL", "EQH", "EQL"):
            assert f"{label} " in structure
        assert "Confirmed breaks:" in structure
        assert "BOS " in structure and "CHoCH " in structure
        recent_swing = item.structure.confirmed_swings[-1]
        assert f"{recent_swing.price:.2f}" in structure
        if item.structure.potential_swings:
            assert "Potential swings (UNCONFIRMED" in structure
        assert "Warnings:" in structure

        levels = window.levels_panel.text()
        assert "Confirmed supports:" in levels
        assert f"resistances: {len(item.levels.resistances)}" in levels
        for level in item.levels.resistances:
            assert f"RESISTANCE {level.price:.2f}" in levels
            assert f"touches {level.touch_count}" in levels
            assert f"strength {level.strength_score:.1f}" in levels

        zones = window.zones_panel.text()
        assert f"Confirmed zones: {len(item.zones.confirmed_zones)}" in zones
        assert f"developing zones (UNCONFIRMED): {len(item.zones.developing_zones)}" in zones
        assert "DEVELOPING (UNCONFIRMED)" in zones
        for zone in item.zones.confirmed_zones:
            assert f"[{zone.low:.2f}–{zone.high:.2f}]" in zones
            assert "retests" in zones
        assert "invalidated" in zones

        backtest = window.backtest_panel.text()
        assert snapshot.backtest is not None
        assert f"Signals evaluated: {snapshot.backtest.signals_evaluated}" in backtest
        assert f"sample size: {snapshot.backtest.overall.total_trades} hypothetical trades" in backtest
        assert "Win rate:" in backtest
        assert "Expectancy:" in backtest
        assert "Max drawdown:" in backtest
        assert "Profit factor:" in backtest
        assert "fixed spread 0.2 price units" in backtest
        assert "commission" in backtest and "slippage" in backtest
        assert "Hypothetical risk sizing:" in backtest
        assert "Average R multiple:" in backtest
        assert "Gross P&L:" in backtest
        assert "Net P&L:" in backtest
        assert "By regime:" in backtest or "By regime " in backtest
        assert "Warning: Insufficient out-of-sample sample" in backtest
        assert "not a real order" in backtest

        for label in (window.indicator_panel, window.structure_panel, window.levels_panel,
                      window.zones_panel, window.backtest_panel):
            assert "Waiting for analysis" not in label.text()
    finally:
        window.close()


def test_none_confluence_score_is_unavailable_and_later_update_recovers(qt_app, tmp_path):
    stale, _ = make_snapshot(Timeframe.M1, stale_hours=1.0)
    assert stale.report.summary.confluence_score is None
    assert stale.report.summary.state.value == "INSUFFICIENT"
    window = TradingDashboard(FailingProvider(), SQLiteCandleRepository(tmp_path / "none.db"))
    window.current_timeframe = Timeframe.M1
    try:
        window._on_analysis(stale)
        summary = window.analysis_summary.text()
        assert "INSUFFICIENT" in summary
        assert "unavailable" in summary
        assert "None" not in summary and "nan" not in summary.lower()
        assert "M1: PARTIAL/STALE" in window.analysis_freshness.text()
        assert "M1 · PARTIAL/STALE" in window.indicator_panel.text()
        assert "UNAVAILABLE" in window.scenario_summary.text()
        assert "not calculated" in window.scenario_summary.text()

        fresh, _ = make_snapshot(Timeframe.M1)
        assert fresh.report.summary.confluence_score is not None
        window._on_analysis(fresh)
        assert "M1: PARTIAL/FRESH" in window.analysis_freshness.text()
        assert window.analysis_summary.text() != summary
        assert "unavailable" not in window.analysis_summary.text()
        assert "Waiting for analysis" not in window.indicator_panel.text()
    finally:
        window.close()


def test_empty_and_missing_timeframe_analysis_shows_unavailable_without_crash(qt_app, tmp_path):
    missing = analyze_dashboard_snapshot(
        {}, symbol="XAUUSD", as_of=datetime(2026, 1, 2, tzinfo=timezone.utc),
        scenario_config=ScenarioConfig(Timeframe.M1), spread_price_units=0.2,
    )
    window = TradingDashboard(FailingProvider(), SQLiteCandleRepository(tmp_path / "missing.db"))
    window.current_timeframe = Timeframe.M1
    try:
        window._on_analysis(missing)
        assert "INSUFFICIENT" in window.analysis_summary.text()
        assert "unavailable" in window.analysis_summary.text()
        for tf in ("D1", "H4", "H1", "M30", "M15", "M5", "M1"):
            assert f"{tf}: MISSING/UNKNOWN · closed candles 0 · close — · no broker history" in window.analysis_freshness.text()
        assert "UNAVAILABLE" in window.scenario_summary.text()
        assert "Decision timeframe M1 is missing" in window.scenario_evidence.text()
        assert "Indicators unavailable." in window.indicator_panel.text()
        assert "No candle stream was supplied for this timeframe." in window.indicator_panel.text()
        assert "Market structure unavailable." in window.structure_panel.text()
        assert "Support/resistance unavailable." in window.levels_panel.text()
        assert "Supply/demand unavailable." in window.zones_panel.text()
        assert "Backtest unavailable: no closed broker candles for M1." in window.backtest_panel.text()
        assert missing.backtest is None and missing.ema_series == ()

        # Invalid payloads must not crash the UI or block later updates.
        window._on_analysis(None)
        assert "Analysis unavailable" in window.analysis_summary.text()
        window._on_analysis("not a snapshot")
        assert "Analysis unavailable" in window.analysis_summary.text()
        later, _ = make_snapshot(Timeframe.M1)
        window._on_analysis(later)
        assert "M1: PARTIAL/FRESH" in window.analysis_freshness.text()
        assert "Indicators unavailable." not in window.indicator_panel.text()
    finally:
        window.close()


def test_every_timeframe_button_switches_dashboard_state(qt_app, tmp_path):
    window = TradingDashboard(FailingProvider(), SQLiteCandleRepository(tmp_path / "buttons.db"))
    try:
        window.feed_state = MarketState.DELAYED.value
        window._update_chart_status()
        for timeframe in Timeframe:
            button = window.tf_buttons[timeframe.value]
            button.click()
            assert window.current_timeframe is timeframe
            assert window.timeframe_detail.text() == timeframe.value
            assert window.chart_status.text() == f"MT5 HISTORY · DELAYED · {timeframe.value}"
            checked = [key.value for key, item in window.tf_buttons.items() if item.isChecked()]
            assert checked == [timeframe.value]
            assert any("setAnalysisLevels([])" in script for script in window._pending_js) or window._chart_loaded
    finally:
        window.close()


def test_right_panel_scrolls_and_keeps_sections_accessible(qt_app, tmp_path):
    snapshot, _ = make_snapshot(Timeframe.M15)
    window = TradingDashboard(FailingProvider(), SQLiteCandleRepository(tmp_path / "scroll.db"))
    window.current_timeframe = Timeframe.M15
    try:
        window._on_analysis(snapshot)
        assert isinstance(window.panel_scroll, QScrollArea)
        assert window.panel_scroll.widgetResizable() is True
        assert window.panel_scroll.widget() is window.panel_content
        assert window.panel_scroll.horizontalScrollBarPolicy() == Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        window.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
        window.resize(1100, 640)
        window.show()
        QApplication.processEvents()
        QTimer.singleShot(0, lambda: None)
        QApplication.processEvents()
        scrollbar = window.panel_scroll.verticalScrollBar()
        assert scrollbar.maximum() > 0
        scrollbar.setValue(scrollbar.maximum())
        assert scrollbar.value() == scrollbar.maximum()
        assert window.panel_content.minimumWidth() <= window.panel_scroll.viewport().width() + 20
        for label in (window.analysis_summary, window.analysis_freshness, window.scenario_summary,
                      window.indicator_panel, window.structure_panel, window.levels_panel,
                      window.zones_panel, window.backtest_panel):
            assert label.text().strip()
    finally:
        window.close()


def test_worker_analysis_stays_off_gui_thread_and_heartbeat_stays_responsive(qt_app, tmp_path):
    provider = RichFakeProvider()
    window = TradingDashboard(provider, SQLiteCandleRepository(tmp_path / "responsive.db"))
    window.show()
    gaps = []
    last = [time.perf_counter()]

    def heartbeat():
        now = time.perf_counter()
        gaps.append(now - last[0])
        last[0] = now

    timer = QTimer()
    timer.setInterval(10)
    timer.timeout.connect(heartbeat)
    timer.start()
    loop = QEventLoop()
    started = time.perf_counter()

    def check():
        if not window.analysis_summary.text().startswith("Waiting") or time.perf_counter() - started > 8.0:
            loop.quit()

    check_timer = QTimer()
    check_timer.setInterval(50)
    check_timer.timeout.connect(check)
    check_timer.start()
    QTimer.singleShot(9000, loop.quit)
    loop.exec()
    timer.stop()
    check_timer.stop()
    try:
        assert not window.analysis_summary.text().startswith("Waiting"), "analysis did not reach the dashboard"
        assert window.worker.thread() is not QApplication.instance().thread()
        assert provider.thread_names and "MainThread" not in provider.thread_names
        assert "M1: PARTIAL/FRESH" in window.analysis_freshness.text()
        assert "Signals evaluated" in window.backtest_panel.text() or "Backtest unavailable" in window.backtest_panel.text()
        assert len(gaps) >= 10
        assert max(gaps) < 0.75, f"GUI heartbeat stalled for {max(gaps):.3f}s"
        assert sum(gaps) / len(gaps) < 0.25
    finally:
        window.close()
