"""Deterministic lookahead/data-leakage regression tests across all analysis stages."""
from datetime import timedelta

import pytest

from gold_intelligence.analysis.backtest import BacktestConfig, _simulate_scenario, walk_forward_validate
from gold_intelligence.analysis.levels import LevelConfig, detect_support_resistance
from gold_intelligence.analysis.multi_timeframe import MultiTimeframeConfig, analyze_multi_timeframe
from gold_intelligence.analysis.multi_timeframe_models import SummaryState
from gold_intelligence.analysis.scenarios import ScenarioConfig, generate_scenarios
from gold_intelligence.analysis.structure import analyze_structure
from gold_intelligence.analysis.zones import detect_supply_demand
from gold_intelligence.market_data.models import Candle, Timeframe
from test_analysis_backtest import make_bars as backtest_bars, scenario as backtest_scenario
from test_analysis_levels_zones import (
    close_of, demand_fixture, permissive_zone_config, repeated_reactions,
)
from test_analysis_multi_timeframe import AS_OF, stream


def _assert_analysis_timestamps_available(report):
    assert report.as_of == AS_OF
    for evidence in report.evidence:
        assert evidence.available_at <= AS_OF
        assert evidence.candle_timestamp <= AS_OF
    for item in report.timeframes:
        assert item.as_of == AS_OF
        if item.latest_closed_at is not None:
            assert item.latest_closed_at <= AS_OF
        if item.structure is not None:
            for swing in item.structure.confirmed_swings:
                assert swing.confirmed_at is not None and swing.confirmed_at <= AS_OF
            for swing in item.structure.potential_swings:
                assert swing.confirmed_at is None
            for event in item.structure.breaks:
                assert event.confirmed_at <= AS_OF
                assert event.candle_timestamp <= AS_OF
                assert event.level_timestamp <= AS_OF
        if item.levels is not None:
            for level in (*item.levels.supports, *item.levels.resistances):
                assert level.creation_timestamp <= AS_OF
                assert level.last_confirmation_timestamp <= AS_OF
                for touch in level.touches:
                    assert touch.pivot_timestamp <= AS_OF
                    assert touch.reaction_confirmed_at <= AS_OF
        if item.zones is not None:
            for zone in item.zones.confirmed_zones:
                assert zone.creation_timestamp <= AS_OF
                assert zone.confirmation_timestamp is not None
                assert zone.confirmation_timestamp <= AS_OF
                assert zone.base_start_timestamp <= AS_OF
                assert zone.departure_timestamp <= AS_OF
                if zone.invalidated_at is not None:
                    assert zone.invalidated_at <= AS_OF
            for zone in item.zones.developing_zones:
                assert zone.confirmation_timestamp is None
                assert zone.base_start_timestamp <= AS_OF


def test_multi_timeframe_and_child_analysis_timestamps_never_exceed_as_of():
    inputs = {timeframe: stream(timeframe) for timeframe in Timeframe}
    report = analyze_multi_timeframe(inputs, symbol="XAUUSD", as_of=AS_OF)
    _assert_analysis_timestamps_available(report)


def test_right_window_swing_confirmation_waits_for_exact_closing_boundary():
    data = backtest_bars([10, 11, 12, 11, 10])  # high pivot at index 2; needs index 3 and 4 closed
    pivot_confirmation = data[4].timestamp + timedelta(minutes=1)
    just_before = pivot_confirmation - timedelta(seconds=1)
    early = analyze_structure(data, as_of=just_before)
    assert not early.confirmed_swings
    assert all(swing.confirmed_at is None for swing in early.potential_swings)
    future = Candle("XAUUSD", Timeframe.M1, pivot_confirmation, 100, 999, 1, 100, 1,
                    provider="synthetic")
    # A future extreme candle cannot confirm the pivot before the right window closes.
    early_with_future = analyze_structure(data + [future], as_of=just_before)
    assert early_with_future == early
    at_close = analyze_structure(data, as_of=pivot_confirmation)
    confirmed_high = next(s for s in at_close.confirmed_swings if s.candle_timestamp == data[2].timestamp)
    assert confirmed_high.confirmed_at == pivot_confirmation
    assert analyze_structure(data + [future], as_of=pivot_confirmation) == at_close


def test_zone_confirmation_waits_for_departure_candle_close_and_ignores_future():
    data = demand_fixture()
    config = permissive_zone_config()
    departure_close = data[4].timestamp + timedelta(minutes=1)
    before = departure_close - timedelta(seconds=1)
    early = detect_supply_demand(data, as_of=before, config=config)
    assert not early.confirmed_zones
    # Supplying the full future fixture at the earlier cut must still not produce a confirmed zone.
    assert detect_supply_demand(data[:4], as_of=before, config=config) == early
    at_close = detect_supply_demand(data, as_of=departure_close, config=config)
    zone = next(z for z in at_close.confirmed_zones if z.confirmation_timestamp is not None)
    assert zone.confirmation_timestamp == departure_close
    assert zone.departure_timestamp == data[4].timestamp
    future = Candle("XAUUSD", Timeframe.M1, data[-1].timestamp + timedelta(minutes=1),
                    100, 999, 1, 100, 1, provider="synthetic")
    assert detect_supply_demand(data + [future], as_of=departure_close, config=config) == at_close
    assert detect_supply_demand(data + [future], as_of=before, config=config) == early


def test_levels_fixed_as_of_are_unchanged_by_future_and_use_available_timestamps():
    original = repeated_reactions()
    cutoff = close_of(original)
    config = LevelConfig(price_tolerance=0.5, min_touches=2, reaction_bars=1, atr_period=2,
                         min_reaction_atr=0.1, left_bars=2, right_bars=2)
    first = detect_support_resistance(original, as_of=cutoff, config=config)
    assert first.supports and first.resistances
    for level in (*first.supports, *first.resistances):
        assert level.last_confirmation_timestamp <= cutoff
        assert all(touch.reaction_confirmed_at <= cutoff for touch in level.touches)
    future_bars = original + [
        Candle("XAUUSD", Timeframe.M1, cutoff + timedelta(minutes=i), 10, 999 if i == 0 else 11,
               1, 10, 1, provider="synthetic") for i in range(3)
    ]
    assert detect_support_resistance(future_bars, as_of=cutoff, config=config) == first


def test_scenarios_at_fixed_as_of_are_identical_with_appended_future_candles():
    base_stream = stream(Timeframe.H1, count=205)
    config = MultiTimeframeConfig(timeframes=(Timeframe.H1,))
    scenario_config = ScenarioConfig(Timeframe.H1)
    base_report = analyze_multi_timeframe({Timeframe.H1: base_stream}, symbol="XAUUSD",
                                          as_of=AS_OF, config=config)
    base_scenarios = generate_scenarios(base_report, config=scenario_config)
    future = [
        Candle("XAUUSD", Timeframe.H1, AS_OF + timedelta(hours=i), 9999, 10000, 9998, 9999, 1,
               provider="broker") for i in range(3)
    ]
    future_report = analyze_multi_timeframe({Timeframe.H1: base_stream + future}, symbol="XAUUSD",
                                            as_of=AS_OF, config=config)
    future_scenarios = generate_scenarios(future_report, config=scenario_config)
    assert future_report == base_report
    assert future_scenarios == base_scenarios
    for item in future_scenarios:
        assert item.analysis_timestamp <= AS_OF
        for ref in (item.entry_reference, item.stop_loss_reference, *item.target_references):
            if ref is not None:
                assert ref.available_at <= AS_OF
                assert ref.source_timestamp <= AS_OF


def test_all_analysis_timeframes_are_causal_when_future_bars_are_appended():
    inputs = {timeframe: stream(timeframe) for timeframe in Timeframe}
    config = MultiTimeframeConfig()
    base = analyze_multi_timeframe(inputs, symbol="XAUUSD", as_of=AS_OF, config=config)
    future_inputs = {
        timeframe: data + [Candle("XAUUSD", timeframe, AS_OF + timedelta(seconds=timeframe.seconds * i),
                                  9999, 10000, 9998, 9999, 1, provider="broker")
                           for i in range(2)]
        for timeframe, data in inputs.items()
    }
    assert analyze_multi_timeframe(future_inputs, symbol="XAUUSD", as_of=AS_OF, config=config) == base
    assert generate_scenarios(base) == generate_scenarios(
        analyze_multi_timeframe(future_inputs, symbol="XAUUSD", as_of=AS_OF, config=config)
    )


def test_backtest_boundary_excludes_still_open_decision_candle():
    data = backtest_bars([100 + i * 0.1 for i in range(30)])
    # One second before the last candle closes: only bars 0..28 are closed.
    as_of = data[-1].timestamp + timedelta(minutes=1) - timedelta(seconds=1)
    oos = data[-5].timestamp + timedelta(minutes=1)
    config = BacktestConfig(
        oos, spread_price_units=0.4, decision_timeframes=(Timeframe.M1,),
        analysis_config=MultiTimeframeConfig(timeframes=(Timeframe.M1,)),
        scenario_config=ScenarioConfig(Timeframe.M1),
    )
    report = walk_forward_validate({Timeframe.M1: data}, symbol="XAUUSD", as_of=as_of, config=config)
    # Bars with close >= oos and close <= as_of: indices 25, 26, 27, 28 = 4 signals.
    assert report.signals_evaluated == 4
    future_bar = Candle("XAUUSD", Timeframe.M1, as_of, 10000, 10001, 9999, 10000, 1,
                        provider="synthetic")
    assert walk_forward_validate({Timeframe.M1: data + [future_bar]}, symbol="XAUUSD",
                                 as_of=as_of, config=config) == report
    # The still-open final bar (index 29) closing after as_of is not included in any trade signal.
    assert all(trade.signal_timestamp <= as_of for trade in report.trades)


def test_simulation_ignores_candles_after_the_exit_bar():
    bars = backtest_bars([101, 101, 102, 110, 500, 1],
                         highs=[102, 102, 103, 111, 501, 2],
                         lows=[100, 100, 99.5, 102, 499, 0.5])
    config = BacktestConfig(START := bars[0].timestamp, spread_price_units=0.5,
                            decision_timeframes=(Timeframe.M1,),
                            analysis_config=MultiTimeframeConfig(timeframes=(Timeframe.M1,)),
                            scenario_config=ScenarioConfig(Timeframe.M1))
    first = _simulate_scenario(backtest_scenario(), bars[:4], signal_index=1, config=config)
    second = _simulate_scenario(backtest_scenario(), bars, signal_index=1, config=config)
    assert first is not None and second is not None
    assert first[1] == second[1] == 3
    assert first[0] == second[0]
    assert first[0].exit_reason == "take_profit"
