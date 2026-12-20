from datetime import datetime, timedelta, timezone

from gold_intelligence.analysis.dashboard_service import analyze_dashboard_snapshot
from gold_intelligence.analysis.multi_timeframe import MultiTimeframeConfig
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
