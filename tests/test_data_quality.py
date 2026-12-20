from datetime import datetime, timedelta, timezone

import pytest

from gold_intelligence.analysis.data_quality import inspect_candle_data
from gold_intelligence.market_data.models import Candle, Timeframe

START = datetime(2025, 1, 1, tzinfo=timezone.utc)


def make_bars(count=5, *, start=START, step_minutes=1):
    return [Candle("XAUUSD", Timeframe.M1, start + timedelta(minutes=step_minutes * i),
                   100 + i, 101 + i, 99 + i, 100.5 + i, 10, provider="synthetic")
            for i in range(count)]


def test_clean_closed_data_passes_without_warnings():
    data = make_bars(5)
    as_of = data[-1].timestamp + timedelta(minutes=1)
    report = inspect_candle_data(data, symbol="XAUUSD", timeframe=Timeframe.M1,
                                 as_of=as_of, provider="synthetic")
    assert report.ok is True
    assert report.total_candles == 5
    assert report.closed_candles == 5
    assert report.incomplete_candles == 0
    assert report.future_candles == 0
    assert report.duplicate_count == 0
    assert report.out_of_order_count == 0
    assert report.gap_count == 0
    assert report.gaps == ()
    assert report.largest_gap_seconds is None
    assert report.warnings == ()


def test_closed_boundary_excludes_incomplete_and_future_candles():
    data = make_bars(5)
    # One second before the last candle closes: 4 closed, 1 incomplete, 0 future.
    before_close = data[-1].timestamp + timedelta(minutes=1) - timedelta(seconds=1)
    report = inspect_candle_data(data, symbol="XAUUSD", timeframe=Timeframe.M1, as_of=before_close)
    assert report.closed_candles == 4
    assert report.incomplete_candles == 1
    assert report.future_candles == 0
    assert any("not closed" in warning for warning in report.warnings)
    # At the exact close boundary the candle is closed.
    at_close = data[-1].timestamp + timedelta(minutes=1)
    closed_report = inspect_candle_data(data, symbol="XAUUSD", timeframe=Timeframe.M1, as_of=at_close)
    assert closed_report.closed_candles == 5
    assert closed_report.incomplete_candles == 0
    # At the close of bar 2, bar 3 starts at as_of (incomplete) and bar 4 is future.
    early = data[2].timestamp + timedelta(minutes=1)
    future_report = inspect_candle_data(data, symbol="XAUUSD", timeframe=Timeframe.M1, as_of=early)
    assert future_report.closed_candles == 3
    assert future_report.incomplete_candles == 1
    assert future_report.future_candles == 1
    assert any("not closed" in warning for warning in future_report.warnings)
    assert any("start after as_of" in warning for warning in future_report.warnings)


def test_gap_is_reported_not_filled():
    data = make_bars(2) + [
        Candle("XAUUSD", Timeframe.M1, START + timedelta(minutes=4), 104, 105, 103, 104, 10,
               provider="synthetic"),
        Candle("XAUUSD", Timeframe.M1, START + timedelta(minutes=5), 104, 105, 103, 104, 10,
               provider="synthetic"),
    ]
    as_of = data[-1].timestamp + timedelta(minutes=1)
    report = inspect_candle_data(data, symbol="XAUUSD", timeframe=Timeframe.M1, as_of=as_of)
    assert report.gap_count == 1
    gap = report.gaps[0]
    assert gap.previous_timestamp == START + timedelta(minutes=1)
    assert gap.next_timestamp == START + timedelta(minutes=4)
    assert gap.missing_seconds == pytest.approx(120.0)
    assert gap.missing_bars == 2
    assert report.largest_gap_seconds == pytest.approx(120.0)
    assert report.closed_candles == 4
    assert report.ok is True  # calendar gaps are reported, not structural corruption
    assert any("Gaps are reported, not filled" in warning for warning in report.warnings)


def test_duplicates_and_out_of_order_are_detected_and_fail_ok():
    data = make_bars(3)
    duplicated = [data[0], data[1], data[1]]
    out_of_order = [data[1], data[0]]
    for sample, expected_dupes, expected_order in ((duplicated, 1, 0), (out_of_order, 0, 1)):
        report = inspect_candle_data(sample, symbol="XAUUSD", timeframe=Timeframe.M1,
                                     as_of=START + timedelta(minutes=5))
        assert report.duplicate_count == expected_dupes
        assert report.out_of_order_count == expected_order
        assert report.ok is False
    report = inspect_candle_data(duplicated, symbol="XAUUSD", timeframe=Timeframe.M1,
                                 as_of=START + timedelta(minutes=5))
    assert any("duplicate timestamp" in warning for warning in report.warnings)
    report = inspect_candle_data(out_of_order, symbol="XAUUSD", timeframe=Timeframe.M1,
                                 as_of=START + timedelta(minutes=5))
    assert any("out-of-order" in warning for warning in report.warnings)


def test_mixed_symbol_timeframe_and_provider_are_detected():
    mixed = [
        Candle("XAUUSD", Timeframe.M1, START, 100, 101, 99, 100, 1, provider="synthetic"),
        Candle("EURUSD", Timeframe.M1, START + timedelta(minutes=1), 100, 101, 99, 100, 1,
               provider="synthetic"),
        Candle("XAUUSD", Timeframe.M1, START + timedelta(minutes=2), 100, 101, 99, 100, 1,
               provider="other"),
        Candle("XAUUSD", Timeframe.H1, START + timedelta(minutes=3), 100, 101, 99, 100, 1,
               provider="synthetic"),
    ]
    report = inspect_candle_data(mixed, symbol="XAUUSD", timeframe=Timeframe.M1,
                                 as_of=START + timedelta(hours=2), provider="synthetic")
    assert report.mixed_identity_count >= 3
    assert report.ok is False
    joined = " ".join(report.warnings)
    assert "symbol" in joined
    assert "timeframe" in joined
    assert "provider" in joined


def test_invalid_arguments_are_rejected():
    data = make_bars(2)
    with pytest.raises(ValueError, match="timezone-aware"):
        inspect_candle_data(data, symbol="XAUUSD", timeframe=Timeframe.M1,
                            as_of=datetime(2025, 1, 1))
    with pytest.raises(TypeError, match="Candle"):
        inspect_candle_data([object()], symbol="XAUUSD", timeframe=Timeframe.M1,
                            as_of=START + timedelta(minutes=1))
