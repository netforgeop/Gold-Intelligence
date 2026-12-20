from datetime import datetime, timedelta, timezone

import pytest

from gold_intelligence.analysis.multi_timeframe import MultiTimeframeConfig, analyze_multi_timeframe
from gold_intelligence.analysis.multi_timeframe_models import Availability, Direction, Freshness, SummaryState
from gold_intelligence.market_data.models import Candle, Timeframe


AS_OF = datetime(2025, 7, 20, tzinfo=timezone.utc)


def stream(timeframe, sign=1, *, count=205, provider="broker", end=AS_OF):
    step = timeframe.seconds
    start = end - timedelta(seconds=step * count)
    out = []
    for index in range(count):
        close = 2000.0 + sign * index * 0.1
        out.append(Candle(
            "XAUUSD", timeframe, start + timedelta(seconds=step * index),
            close - sign * 0.02, close + 0.15, close - 0.15, close, 12,
            provider=provider,
        ))
    return out


def test_all_expected_timeframes_are_independently_reported_and_traced():
    inputs = {tf: stream(tf) for tf in Timeframe}
    report = analyze_multi_timeframe(inputs, symbol="XAUUSD", as_of=AS_OF)
    assert report.expected_timeframes == (Timeframe.D1, Timeframe.H4, Timeframe.H1,
                                          Timeframe.M30, Timeframe.M15, Timeframe.M5, Timeframe.M1)
    assert {item.timeframe for item in report.timeframes} == set(Timeframe)
    for item in report.timeframes:
        assert item.availability is Availability.PARTIAL or item.availability is Availability.READY
        assert item.latest_closed_at == AS_OF
        assert item.latest_candle_timestamp + timedelta(seconds=item.timeframe.seconds) == AS_OF
        assert item.provider == "broker"
        assert item.ema_alignment is Direction.BULLISH
        assert item.trend is Direction.BULLISH
    assert report.summary.state is SummaryState.BULLISH
    assert report.summary.confluence_score == 1.0
    assert report.summary.bearish_weight == 0
    assert report.evidence
    assert all(item.available_at <= AS_OF for item in report.evidence)
    assert all(item.candle_timestamp <= AS_OF for item in report.evidence)


def test_opposing_timeframes_are_preserved_as_mixed_not_forced_direction():
    inputs = {Timeframe.D1: stream(Timeframe.D1, sign=1),
              Timeframe.M1: stream(Timeframe.M1, sign=-1)}
    report = analyze_multi_timeframe(inputs, symbol="XAUUSD", as_of=AS_OF)
    assert report.for_timeframe(Timeframe.D1).trend is Direction.BULLISH
    assert report.for_timeframe(Timeframe.M1).trend is Direction.BEARISH
    assert report.summary.state is SummaryState.MIXED
    assert report.summary.direction is Direction.CONFLICTED
    assert report.summary.confluence_score is not None
    assert report.summary.conflicts
    assert report.summary.bullish_weight > 0 and report.summary.bearish_weight > 0


def test_missing_timeframes_are_explicit_without_substitution():
    report = analyze_multi_timeframe({Timeframe.M5: stream(Timeframe.M5)},
                                     symbol="XAUUSD", as_of=AS_OF)
    assert report.for_timeframe(Timeframe.M1).availability is Availability.MISSING
    assert report.for_timeframe(Timeframe.M5).candle_count == 205
    assert Timeframe.M1 in report.summary.missing_timeframes


def test_unfinished_candles_excluded_and_warmup_is_partial():
    short = stream(Timeframe.M15, count=20)
    # Move as_of to the close of the penultimate bar so the final bar remains open.
    cutoff = short[-2].timestamp + timedelta(seconds=Timeframe.M15.seconds)
    report = analyze_multi_timeframe({Timeframe.M15: short}, symbol="XAUUSD", as_of=cutoff)
    item = report.for_timeframe(Timeframe.M15)
    assert item.candle_count == 19
    assert item.latest_closed_at == cutoff
    assert item.ema_alignment is Direction.UNKNOWN
    assert item.availability is Availability.PARTIAL
    assert any("warm-up" in warning for warning in item.warnings)


def test_stale_data_remains_visible_but_is_excluded_from_score():
    old_end = AS_OF - timedelta(hours=1)
    data = stream(Timeframe.M1, end=old_end)
    report = analyze_multi_timeframe(
        {Timeframe.M1: data}, symbol="XAUUSD", as_of=AS_OF,
        config=MultiTimeframeConfig(stale_after_periods=3),
    )
    item = report.for_timeframe(Timeframe.M1)
    assert item.freshness is Freshness.STALE
    assert item.trend is Direction.BULLISH
    assert report.summary.state is SummaryState.INSUFFICIENT
    assert report.summary.stale_timeframes == (Timeframe.M1,)
    assert report.evidence
    assert all(not evidence.eligible_for_confluence for evidence in report.evidence)
    assert all(evidence.exclusion_reason for evidence in report.evidence)


def test_malformed_timeframe_stream_is_reported_invalid():
    data = stream(Timeframe.M5)
    report = analyze_multi_timeframe({Timeframe.M1: data}, symbol="XAUUSD", as_of=AS_OF)
    assert report.for_timeframe(Timeframe.M1).availability is Availability.INVALID
    assert "timeframe key M1" in report.for_timeframe(Timeframe.M1).warnings[0]


def test_multiple_providers_are_not_combined():
    report = analyze_multi_timeframe(
        {Timeframe.H4: stream(Timeframe.H4, provider="BrokerA"),
         Timeframe.M5: stream(Timeframe.M5, provider="BrokerB")},
        symbol="XAUUSD", as_of=AS_OF,
    )
    assert report.summary.source_conflict
    assert report.summary.state is SummaryState.MIXED
    assert report.summary.confluence_score is None
    assert report.summary.bullish_weight == report.summary.bearish_weight == 0
    assert all(not evidence.eligible_for_confluence for evidence in report.evidence)
    assert any("Multiple provider identities" in warning for warning in report.warnings)


def test_fixed_as_of_prefix_no_lookahead_and_determinism():
    prefix = stream(Timeframe.H1, count=205)
    later = prefix + [Candle("XAUUSD", Timeframe.H1, AS_OF, 9999, 10000, 9998, 9999, 1, provider="broker")]
    config = MultiTimeframeConfig(timeframes=(Timeframe.H1,))
    left = analyze_multi_timeframe({Timeframe.H1: prefix}, symbol="XAUUSD", as_of=AS_OF, config=config)
    right = analyze_multi_timeframe({Timeframe.H1: later}, symbol="XAUUSD", as_of=AS_OF, config=config)
    assert left == right
    assert left == analyze_multi_timeframe({Timeframe.H1: prefix}, symbol="XAUUSD", as_of=AS_OF, config=config)
    assert all(e.available_at <= AS_OF for e in left.evidence)


def test_invalid_symbol_and_naive_as_of_fail_explicitly():
    with pytest.raises(ValueError, match="timezone-aware"):
        analyze_multi_timeframe({}, symbol="XAUUSD", as_of=datetime(2025, 1, 1))
    with pytest.raises(ValueError, match="symbol"):
        analyze_multi_timeframe({}, symbol="", as_of=AS_OF)
    data = stream(Timeframe.M1)
    invalid = analyze_multi_timeframe({Timeframe.M1: [Candle(
        "EURUSD", c.timeframe, c.timestamp, c.open, c.high, c.low, c.close,
        c.tick_volume, c.provider,
    ) for c in data]}, symbol="XAUUSD", as_of=AS_OF)
    assert invalid.for_timeframe(Timeframe.M1).availability is Availability.INVALID
    assert "expected symbol" in invalid.for_timeframe(Timeframe.M1).warnings[0]
