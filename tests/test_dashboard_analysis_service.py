from datetime import datetime, timedelta, timezone

from gold_intelligence.analysis.dashboard_service import (
    analyze_dashboard_snapshot, run_dashboard_backtest,
)
from gold_intelligence.analysis.indicators import calculate_ema
from gold_intelligence.analysis.multi_timeframe import MultiTimeframeConfig
from gold_intelligence.analysis.scenarios import ScenarioConfig
from gold_intelligence.market_data.models import Candle, Timeframe


def test_snapshot_has_explicit_missing_timeframes_and_as_of_cut():
    start = datetime(2025, 1, 1, tzinfo=timezone.utc)
    candles = [Candle("XAUUSD", Timeframe.M1, start + timedelta(minutes=i), 2000+i,
                      2001+i, 1999+i, 2000+i, 5, provider="mock") for i in range(20)]
    cut = start + timedelta(minutes=20)
    result = analyze_dashboard_snapshot(
        {Timeframe.M1: candles}, symbol="XAUUSD", as_of=cut,
        analysis_config=MultiTimeframeConfig(timeframes=(Timeframe.M1, Timeframe.M5)),
    )
    assert result.report.as_of == cut
    assert result.report.for_timeframe(Timeframe.M1).latest_closed_at == cut
    assert result.report.for_timeframe(Timeframe.M5).availability.value == "MISSING"
    assert len(result.scenarios) == 3
    assert result.calculated_at.tzinfo is timezone.utc
    assert result.backtest is None
    assert "spread" in result.backtest_note


def _candles(timeframe=Timeframe.M15, count=320):
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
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
        out.append(Candle("XAUUSD", timeframe, start + timedelta(seconds=step * i),
                          open_, high, low, close, 10, provider="synthetic"))
    return out


def test_stale_and_missing_decision_timeframe_never_substitutes_data():
    m5 = _candles(Timeframe.M5, 120)
    cut = m5[-1].timestamp + timedelta(seconds=Timeframe.M5.seconds) + timedelta(hours=1)
    stale = analyze_dashboard_snapshot(
        {Timeframe.M5: m5}, symbol="XAUUSD", as_of=cut,
        analysis_config=MultiTimeframeConfig(timeframes=(Timeframe.M5,)),
        scenario_config=ScenarioConfig(Timeframe.M5), spread_price_units=0.2,
    )
    assert stale.report.for_timeframe(Timeframe.M5).availability.value == "PARTIAL"
    assert stale.report.for_timeframe(Timeframe.M5).freshness.value == "STALE"
    assert stale.report.summary.state.value == "INSUFFICIENT"
    assert stale.report.summary.confluence_score is None
    assert all(scenario.status.value == "UNAVAILABLE" for scenario in stale.scenarios)

    missing = analyze_dashboard_snapshot(
        {Timeframe.M5: m5}, symbol="XAUUSD", as_of=cut,
        scenario_config=ScenarioConfig(Timeframe.M1), spread_price_units=0.2,
    )
    assert missing.report.for_timeframe(Timeframe.M1).availability.value == "MISSING"
    assert missing.report.for_timeframe(Timeframe.M1).candle_count == 0
    assert missing.report.for_timeframe(Timeframe.M1).latest_close is None
    assert Timeframe.M1 in missing.report.summary.missing_timeframes
    assert missing.decision_timeframe is Timeframe.M1
    assert missing.ema_series == ()
    assert all(scenario.status.value == "UNAVAILABLE" for scenario in missing.scenarios)
    assert missing.backtest is None
    assert "no closed broker candles for M1" in missing.backtest_note


def test_ema_overlay_comes_from_existing_indicator_module_without_future_data():
    candles = _candles(Timeframe.M15)
    cut = candles[-1].timestamp + timedelta(seconds=Timeframe.M15.seconds)
    snapshot = analyze_dashboard_snapshot(
        {Timeframe.M15: candles}, symbol="XAUUSD", as_of=cut,
        analysis_config=MultiTimeframeConfig(timeframes=(Timeframe.M15,)),
        scenario_config=ScenarioConfig(Timeframe.M15), spread_price_units=0.2,
    )
    series = dict(snapshot.ema_series)
    assert set(series) == {"EMA20", "EMA50", "EMA100", "EMA200"}
    for name, period in (("EMA20", 20), ("EMA50", 50), ("EMA100", 100), ("EMA200", 200)):
        expected = calculate_ema(candles, period)
        expected_points = [(c.timestamp, v) for c, v in zip(candles, expected.values) if v is not None]
        assert list(series[name]) == expected_points
        assert all(ts + timedelta(seconds=Timeframe.M15.seconds) <= cut for ts, _ in series[name])


def test_dashboard_backtest_uses_selected_timeframe_and_explicit_spread():
    candles = _candles(Timeframe.M15)
    cut = candles[-1].timestamp + timedelta(seconds=Timeframe.M15.seconds)
    snapshot = analyze_dashboard_snapshot(
        {Timeframe.M15: candles}, symbol="XAUUSD", as_of=cut,
        analysis_config=MultiTimeframeConfig(timeframes=(Timeframe.M15,)),
        scenario_config=ScenarioConfig(Timeframe.M15), spread_price_units=0.2,
    )
    backtest = snapshot.backtest
    assert backtest is not None
    assert backtest.evaluation_timeframes == (Timeframe.M15,)
    assert backtest.spread_price_units == 0.2
    assert backtest.signals_evaluated == 120
    assert snapshot.backtest_note is None
    assert snapshot.backtest_spread_price_units == 0.2
    assert any("Insufficient out-of-sample sample" in warning for warning in backtest.warnings)

    report, note = run_dashboard_backtest(
        {Timeframe.M15: candles}, symbol="XAUUSD", as_of=cut,
        scenario_config=ScenarioConfig(Timeframe.M15), spread_price_units=None,
    )
    assert report is None
    assert "explicit positive broker spread" in note
    report_zero, note_zero = run_dashboard_backtest(
        {Timeframe.M15: candles}, symbol="XAUUSD", as_of=cut,
        scenario_config=ScenarioConfig(Timeframe.M15), spread_price_units=0.0,
    )
    assert report_zero is None and "spread" in note_zero
