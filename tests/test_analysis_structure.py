from datetime import datetime, timedelta, timezone

import pytest

from gold_intelligence.analysis.structure import (
    BreakKind, ConfirmationStatus, SwingClassification, SwingKind,
    StructureBias, analyze_structure,
)
from gold_intelligence.market_data.models import Candle, Timeframe


START = datetime(2025, 1, 1, tzinfo=timezone.utc)


def bars(highs, lows=None, closes=None):
    lows = lows if lows is not None else [9.0] * len(highs)
    closes = closes if closes is not None else [10.0] * len(highs)
    return [Candle("XAUUSD", Timeframe.M1, START + timedelta(minutes=i), closes[i],
                   max(highs[i], closes[i]), min(lows[i], closes[i]), closes[i], 20,
                   provider="synthetic")
            for i in range(len(highs))]


def at_close(data, count=None):
    last = data[(count or len(data)) - 1]
    return last.timestamp + timedelta(seconds=60)


def test_swing_confirmation_waits_for_two_closed_right_candles():
    data = bars([10, 11, 12, 11, 10])
    before_right_close = analyze_structure(data, as_of=data[3].timestamp + timedelta(seconds=60))
    assert not before_right_close.confirmed_swings
    assert any(point.status is ConfirmationStatus.POTENTIAL for point in before_right_close.potential_swings)

    after_two_right = analyze_structure(data, as_of=at_close(data))
    high = next(s for s in after_two_right.confirmed_swings if s.kind is SwingKind.HIGH)
    assert high.candle_timestamp == data[2].timestamp
    assert high.confirmed_at == data[4].timestamp + timedelta(minutes=1)
    assert high.status is ConfirmationStatus.CONFIRMED
    assert high.classification is SwingClassification.SWING_HIGH


def test_tail_extreme_is_potential_only_until_required_right_bars_close():
    data = bars([10, 11, 12, 11])
    result = analyze_structure(data, as_of=at_close(data))
    assert not result.confirmed_swings
    assert any(s.kind is SwingKind.HIGH and s.status is ConfirmationStatus.POTENTIAL for s in result.potential_swings)
    assert all(s.classification is None and s.confirmed_at is None for s in result.potential_swings)
    assert result.bias is StructureBias.NEUTRAL
    assert not result.breaks


def test_confirmed_highs_classify_hh_equal_and_lh():
    highs = [10, 11, 12, 11, 10, 10, 12, 11, 10, 10, 11, 10, 9]
    result = analyze_structure(bars(highs), as_of=at_close(bars(highs)))
    swing_highs = [p for p in result.confirmed_swings if p.kind is SwingKind.HIGH]
    assert [p.classification for p in swing_highs] == [
        SwingClassification.SWING_HIGH, SwingClassification.EQUAL_HIGH,
        SwingClassification.LOWER_HIGH,
    ]


def test_confirmed_lows_classify_hl_and_ll():
    lows = [9, 8, 7, 8, 9, 9, 8, 8.5, 9, 9, 6, 8, 9]
    highs = [11] * len(lows)
    result = analyze_structure(bars(highs, lows=lows), as_of=at_close(bars(highs, lows=lows)))
    swing_lows = [p for p in result.confirmed_swings if p.kind is SwingKind.LOW]
    assert [p.classification for p in swing_lows] == [
        SwingClassification.SWING_LOW, SwingClassification.HIGHER_LOW,
        SwingClassification.LOWER_LOW,
    ]


def test_conflicting_higher_highs_and_lower_lows_do_not_force_directional_bias():
    highs = [11, 11, 12, 11, 11, 11, 14, 11, 11, 11, 13, 11, 10]
    lows = [9, 8, 8, 8, 7, 8, 8, 7, 6, 8, 8, 8, 9]
    data = bars(highs, lows=lows)
    result = analyze_structure(data, as_of=at_close(data))
    kinds = {point.classification for point in result.confirmed_swings}
    assert SwingClassification.HIGHER_HIGH in kinds
    assert SwingClassification.LOWER_LOW in kinds
    assert result.bias is StructureBias.NEUTRAL


def test_tied_extrema_are_not_arbitrarily_selected():
    data = bars([10, 11, 12,  12, 11, 10])
    result = analyze_structure(data, as_of=at_close(data))
    assert not result.confirmed_swings
    assert any("Tied extrema" in warning for warning in result.warnings)


def test_bos_and_choch_require_close_crosses_and_use_confirmed_levels():
    highs = [10, 11, 11, 11, 11, 11, 11, 12, 11, 10, 13, 11]
    lows =  [9, 8.5, 8, 8.5, 9, 7, 8, 9, 10, 11, 12, 10]
    closes = [9.5, 9, 9, 9, 9, 7.5, 8, 9, 10, 11, 13, 10]
    data = bars(highs, lows=lows, closes=closes)
    result = analyze_structure(data, as_of=at_close(data))
    assert [(event.direction, event.kind) for event in result.breaks] == [
        (StructureBias.BEARISH, BreakKind.BOS),
        (StructureBias.BULLISH, BreakKind.CHOCH),
    ]
    assert result.breaks[0].candle_timestamp == data[5].timestamp
    assert result.breaks[0].level_timestamp == data[2].timestamp
    assert result.breaks[1].candle_timestamp == data[10].timestamp
    assert result.bias is StructureBias.BULLISH


def test_wick_through_without_close_does_not_break_structure():
    highs = [10, 11, 12, 11, 10, 13, 11, 10]
    lows = [9] * len(highs)
    closes = [10, 10, 10, 10, 10, 11.5, 10, 10]
    data = bars(highs, lows=lows, closes=closes)
    result = analyze_structure(data, as_of=at_close(data))
    assert not result.breaks


def test_insufficient_history_is_neutral_and_warned():
    data = bars([10, 11, 12, 11])
    result = analyze_structure(data[:2], as_of=at_close(data, 2))
    assert result.closed_candle_count == 2
    assert not result.confirmed_swings
    assert result.bias is StructureBias.NEUTRAL
    assert any("Insufficient closed history" in warning for warning in result.warnings)


def test_open_candles_are_excluded_from_confirmation():
    data = bars([10, 11, 12, 11, 10])
    # Last candle's close boundary is after as_of; pivot lacks its second closed right bar.
    result = analyze_structure(data, as_of=data[3].timestamp + timedelta(seconds=60))
    assert result.closed_candle_count == 4
    assert not result.confirmed_swings
    assert result.potential_swings


def test_fixed_analysis_time_ignores_future_candles():
    prefix = bars([10, 11, 12, 11, 10, 11, 12])
    future = bars([10, 11, 12, 11, 10, 11, 12, 11, 10, 999])
    cutoff = at_close(prefix)
    first = analyze_structure(prefix, as_of=cutoff)
    with_future = analyze_structure(future, as_of=cutoff)
    assert first == with_future


def test_prefix_outputs_do_not_use_future_pivot_confirmation():
    data = bars([10, 11, 12, 11, 10, 11, 13, 11, 10, 12, 10, 9])
    full = analyze_structure(data, as_of=at_close(data))
    for prefix_size in range(1, len(data) + 1):
        prefix = data[:prefix_size]
        cutoff = at_close(prefix)
        partial = analyze_structure(prefix, as_of=cutoff)
        expected_swings = tuple(p for p in full.confirmed_swings if p.confirmed_at <= cutoff)
        expected_breaks = tuple(p for p in full.breaks if p.confirmed_at <= cutoff)
        assert partial.confirmed_swings == expected_swings
        assert partial.breaks == expected_breaks


def test_invalid_input_order_identity_and_parameters_rejected():
    data = bars([10, 11, 12, 11, 10])
    with pytest.raises(ValueError, match="chronological"):
        analyze_structure([data[0], data[2], data[1]], as_of=at_close(data))
    mixed = [data[0], Candle("XAUUSD", Timeframe.M5, data[1].timestamp, 10, 11, 9, 10, 1, provider="synthetic")]
    with pytest.raises(ValueError, match="one symbol"):
        analyze_structure(mixed, as_of=at_close(data))
    with pytest.raises(ValueError, match="positive"):
        analyze_structure(data, as_of=at_close(data), right_bars=0)
