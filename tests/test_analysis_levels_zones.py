from datetime import datetime, timedelta, timezone

import pytest

from gold_intelligence.analysis.levels import LevelConfig, detect_support_resistance
from gold_intelligence.analysis.zones import (
    ZoneConfig, ZoneDirection, ZoneFreshness, ZoneState, detect_supply_demand,
)
from gold_intelligence.market_data.models import Candle, Timeframe


START = datetime(2025, 1, 1, tzinfo=timezone.utc)


def make_bars(highs, lows, closes=None, opens=None):
    closes = closes if closes is not None else [10.0] * len(highs)
    opens = opens if opens is not None else closes
    return [Candle("XAUUSD", Timeframe.M1, START + timedelta(minutes=i), opens[i],
                   max(highs[i], opens[i], closes[i]), min(lows[i], opens[i], closes[i]),
                   closes[i], 20, provider="synthetic")
            for i in range(len(highs))]


def close_of(data, count=None):
    candle = data[(count or len(data)) - 1]
    return candle.timestamp + timedelta(seconds=60)


def repeated_reactions():
    lows = [9, 8.5, 8, 9, 9, 8.5, 8, 9, 9, 9, 9, 9]
    highs = [10.5, 10.5, 10, 11, 10.5, 10.5, 10, 11, 10.5, 10.5, 10.5, 10.5]
    return make_bars(highs, lows)


def test_confirmed_reactions_cluster_into_explained_support_and_resistance():
    data = repeated_reactions()
    result = detect_support_resistance(
        data, as_of=close_of(data),
        config=LevelConfig(price_tolerance=0.5, min_touches=2, reaction_bars=1,
                           atr_period=2, min_reaction_atr=0.1, left_bars=2, right_bars=2),
    )
    assert len(result.supports) == len(result.resistances) == 1
    support, resistance = result.supports[0], result.resistances[0]
    assert support.price == pytest.approx(8.0)
    assert support.touch_count == 2
    assert support.creation_timestamp == data[4].timestamp + timedelta(minutes=1)
    assert support.last_confirmation_timestamp == data[8].timestamp + timedelta(minutes=1)
    assert 0 < support.strength_score <= 100
    assert "2 confirmed support" in support.explanation
    assert resistance.kind == "RESISTANCE" and resistance.touch_count == 2


def test_separated_reaction_clusters_remain_distinct_levels():
    lows = [20, 19, 8, 19, 20, 19, 8, 19, 20, 19, 15, 19, 20, 19, 15, 19, 20, 19]
    highs = [25] * len(lows)
    data = make_bars(highs, lows, closes=[20] * len(lows))
    result = detect_support_resistance(
        data, as_of=close_of(data),
        config=LevelConfig(price_tolerance=1.0, min_touches=2, reaction_bars=1,
                           atr_period=2, min_reaction_atr=0.1, left_bars=2, right_bars=2),
    )
    assert [level.price for level in result.supports] == [8.0, 15.0]
    assert all(level.touch_count == 2 for level in result.supports)


def test_unfinished_reaction_window_does_not_create_a_level():
    data = repeated_reactions()[:6]
    result = detect_support_resistance(
        data, as_of=close_of(data),
        config=LevelConfig(min_touches=2, reaction_bars=3, atr_period=2,
                           min_reaction_atr=0.1, left_bars=2, right_bars=2),
    )
    assert not result.supports and not result.resistances
    assert any("complete reaction window" in warning for warning in result.warnings)


def test_levels_do_not_rewrite_at_fixed_analysis_time_with_later_prices():
    original = repeated_reactions()
    # Append an extreme only after the fixed as-of cutoff.
    last = original[-1]
    extra = Candle("XAUUSD", Timeframe.M1, last.timestamp + timedelta(minutes=1), 10, 999, 1, 10, 1, provider="synthetic")
    later = original + [extra]
    cutoff = close_of(original)
    config = LevelConfig(price_tolerance=0.5, min_touches=2, reaction_bars=1, atr_period=2,
                         min_reaction_atr=0.1, left_bars=2, right_bars=2)
    assert detect_support_resistance(original, as_of=cutoff, config=config) == detect_support_resistance(later, as_of=cutoff, config=config)


def demand_fixture():
    # One compact base at index 3, confirmed upward departure at 4, retest at 5,
    # invalidation by a close under the base low at 6.
    raw = [
        (10, 11, 9, 10), (10, 11, 9, 10), (10, 11, 9, 10),
        (10.02, 10.1, 9.9, 10), (10.1, 12.2, 10.1, 12),
        (10.1, 10.3, 9.95, 10.2), (10, 10.1, 9.7, 9.8),
    ]
    return [Candle("XAUUSD", Timeframe.M1, START + timedelta(minutes=i), o, h, l, c, 10, provider="synthetic")
            for i, (o, h, l, c) in enumerate(raw)]


def permissive_zone_config(**overrides):
    values = dict(atr_period=2, max_body_ratio=0.3, max_base_range_atr=0.2,
                  departure_window=2, min_departure_atr=0.3)
    values.update(overrides)
    return ZoneConfig(**values)


def test_demand_zone_has_explanation_strength_freshness_and_invalidation():
    data = demand_fixture()
    result = detect_supply_demand(data, as_of=close_of(data), config=permissive_zone_config())
    zone = next(z for z in result.confirmed_zones if z.direction is ZoneDirection.DEMAND)
    assert zone.state is ZoneState.CONFIRMED
    assert zone.low == pytest.approx(9.9) and zone.high == pytest.approx(10.1)
    assert zone.base_start_timestamp == data[3].timestamp
    assert zone.departure_timestamp == data[4].timestamp
    assert zone.confirmation_timestamp == data[4].timestamp + timedelta(minutes=1)
    assert zone.directional_departure_atr >= 0.3
    assert zone.retest_count == 1
    assert zone.freshness is ZoneFreshness.INVALIDATED
    assert zone.invalidated_at == data[6].timestamp + timedelta(minutes=1)
    assert "compact base" in zone.explanation and "directional close" in zone.explanation


def test_zone_freshness_advances_from_fresh_to_tested():
    data = demand_fixture()
    config = permissive_zone_config()
    fresh = detect_supply_demand(data[:5], as_of=close_of(data, 5), config=config)
    assert fresh.confirmed_zones[0].freshness is ZoneFreshness.FRESH
    tested = detect_supply_demand(data[:6], as_of=close_of(data, 6), config=config)
    assert tested.confirmed_zones[0].freshness is ZoneFreshness.TESTED
    assert tested.confirmed_zones[0].retest_count == 1


def test_supply_zone_is_detected_from_downward_departure():
    raw = [(10, 11, 9, 10), (10, 11, 9, 10), (10, 11, 9, 10),
           (10.02, 10.1, 9.9, 10), (10, 10.1, 7.8, 8)]
    data = [Candle("XAUUSD", Timeframe.M1, START + timedelta(minutes=i), o, h, l, c, 1, provider="synthetic")
            for i, (o, h, l, c) in enumerate(raw)]
    result = detect_supply_demand(data, as_of=close_of(data), config=permissive_zone_config())
    zone = next(z for z in result.confirmed_zones if z.direction is ZoneDirection.SUPPLY)
    assert zone.state is ZoneState.CONFIRMED
    assert zone.freshness is ZoneFreshness.FRESH
    assert "supply zone" in zone.explanation


def test_developing_base_is_separate_and_never_asserted_as_confirmed():
    complete = demand_fixture()
    prefix = complete[:4]
    result = detect_supply_demand(prefix, as_of=close_of(prefix), config=permissive_zone_config())
    assert not result.confirmed_zones
    assert result.developing_zones
    assert all(z.state is ZoneState.DEVELOPING and z.confirmation_timestamp is None for z in result.developing_zones)
    assert any("Unconfirmed" in z.explanation for z in result.developing_zones)


def test_zone_detection_is_causal_at_fixed_analysis_time():
    complete = demand_fixture()
    prefix = complete[:4]
    cutoff = close_of(prefix)
    config = permissive_zone_config()
    earlier = detect_supply_demand(prefix, as_of=cutoff, config=config)
    with_future = detect_supply_demand(complete, as_of=cutoff, config=config)
    assert earlier == with_future


def test_zone_departure_threshold_and_expired_base_are_respected():
    data = demand_fixture()
    no_strong_departure = detect_supply_demand(
        data[:6], as_of=close_of(data[:6]),
        config=permissive_zone_config(min_departure_atr=100, max_body_ratio=0.12),
    )
    assert not no_strong_departure.confirmed_zones
    assert not no_strong_departure.developing_zones


def test_invalid_time_and_mixed_input_are_rejected():
    data = repeated_reactions()
    with pytest.raises(ValueError, match="timezone-aware"):
        detect_support_resistance(data, as_of=datetime(2025, 1, 1))
    mixed = data[:1] + [Candle("XAUUSD", Timeframe.H4, data[1].timestamp, 10, 11, 9, 10, 1, provider="synthetic")]
    with pytest.raises(ValueError, match="one symbol"):
        detect_supply_demand(mixed, as_of=close_of(mixed))
