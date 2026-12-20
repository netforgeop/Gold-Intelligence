from datetime import datetime, timedelta, timezone

import pytest

from gold_intelligence.analysis.levels import LevelConfig
from gold_intelligence.analysis.multi_timeframe import MultiTimeframeConfig
from gold_intelligence.analysis.multi_timeframe_models import Direction
from gold_intelligence.analysis.scenario_quality import (
    ScenarioQualityConfig, ScenarioResolution, resolve_scenario, track_scenarios,
)
from gold_intelligence.analysis.scenarios import (
    MarketScenario, PriceReference, ScenarioConfig, ScenarioKind, ScenarioStatus,
)
from gold_intelligence.analysis.zones import ZoneConfig
from gold_intelligence.market_data.models import Candle, Timeframe

START = datetime(2025, 1, 1, tzinfo=timezone.utc)


def bars(rows):
    out = []
    for index, (open_, high, low, close) in enumerate(rows):
        out.append(Candle("XAUUSD", Timeframe.M1, START + timedelta(minutes=index),
                          open_, high, low, close, 10, provider="synthetic"))
    return out


def scenario(kind=ScenarioKind.BULLISH, *, status=ScenarioStatus.TRIGGERED,
             entry=(99, 100), stop=(94, 95), targets=((110, 111),), direction=None):
    direction = direction or (Direction.BEARISH if kind is ScenarioKind.BEARISH else Direction.BULLISH)
    def ref(ref_kind, bounds, note):
        return PriceReference(ref_kind, Timeframe.M1, bounds[0], bounds[1], START, START, note)
    return MarketScenario(
        kind=kind, status=status, direction=direction,
        analysis_timestamp=START, decision_timeframe=Timeframe.M1,
        rationale="test", entry_conditions="entry",
        entry_reference=ref("ENTRY", entry, "entry") if entry is not None else None,
        invalidation_conditions="stop",
        stop_loss_reference=ref("STOP", stop, "stop") if stop is not None else None,
        target_references=tuple(ref("TARGET", item, "target") for item in targets),
        risk_reward=2.0 if stop is not None and targets else None,
        expiration_conditions="expire", supporting_evidence_ids=("e1",),
        conflicting_evidence_ids=(), failure_reasons=("test reason",) if status is ScenarioStatus.UNAVAILABLE else (),
    )


def test_target_first_records_time_and_bars_to_resolution():
    data = bars([
        (100, 101, 99, 100),      # decision bar
        (100, 101, 99.5, 100),    # entry touch, no target/stop
        (101, 106, 100.5, 105),
        (105, 112, 104, 111),     # target 110 touched
    ])
    result = resolve_scenario(scenario(), data, decision_index=0,
                              config=ScenarioQualityConfig(warmup_bars=0, entry_wait_bars=2, max_holding_bars=5))
    assert result.resolution is ScenarioResolution.TARGET_FIRST
    assert result.bars_to_resolution == 3
    assert result.resolution_timestamp == data[3].timestamp + timedelta(minutes=1)
    assert result.resolution_price == pytest.approx(110)
    assert result.active_start_index == 0 and result.active_end_index == 3
    assert "First target" in result.reason


def test_same_candle_stop_and_target_counts_invalidation_first():
    data = bars([
        (100, 101, 99, 100),
        (100, 101, 99.5, 100),
        (100, 112, 94, 101),  # touches both stop 95 and target 110
    ])
    result = resolve_scenario(scenario(), data, decision_index=0,
                              config=ScenarioQualityConfig(warmup_bars=0, entry_wait_bars=2, max_holding_bars=5))
    assert result.resolution is ScenarioResolution.INVALIDATION_FIRST
    assert result.bars_to_resolution == 2
    assert result.resolution_price == pytest.approx(95)
    assert result.resolution_timestamp == data[2].timestamp + timedelta(minutes=1)
    assert "conservative" in result.reason


def test_stop_on_entry_candle_and_target_only_on_entry_candle():
    stopped = bars([
        (100, 101, 99, 100),
        (100, 102, 94, 100),  # entry bar also touches stop 95
    ])
    result = resolve_scenario(scenario(), stopped, decision_index=0,
                              config=ScenarioQualityConfig(warmup_bars=0, entry_wait_bars=1, max_holding_bars=1))
    assert result.resolution is ScenarioResolution.INVALIDATION_FIRST
    assert result.bars_to_resolution == 1

    target_on_entry_only = bars([
        (100, 101, 99, 100),
        (100, 112, 99.5, 100),  # target touched only on entry bar; ignored
        (100, 101, 99, 100),    # later bar touches neither
    ])
    result = resolve_scenario(scenario(), target_on_entry_only, decision_index=0,
                              config=ScenarioQualityConfig(warmup_bars=0, entry_wait_bars=1, max_holding_bars=2))
    assert result.resolution is ScenarioResolution.UNRESOLVED
    assert result.bars_to_resolution is None
    assert result.resolution_timestamp is None


def test_not_entered_and_unresolved_are_recorded_with_reason():
    never_touches = bars([
        (100, 101, 99, 100),
        (102, 103, 101.5, 102),
        (103, 104, 102.5, 103),
    ])
    result = resolve_scenario(scenario(), never_touches, decision_index=0,
                              config=ScenarioQualityConfig(warmup_bars=0, entry_wait_bars=2, max_holding_bars=5))
    assert result.resolution is ScenarioResolution.NOT_ENTERED
    assert result.active_end_index == 2
    assert result.resolution_timestamp is None
    assert "not touched within entry_wait_bars" in result.reason

    unresolved_bars = bars([
        (100, 101, 99, 100),
        (100, 101, 99.5, 100),
        (100, 101, 99, 100),
    ])
    result = resolve_scenario(scenario(), unresolved_bars, decision_index=0,
                              config=ScenarioQualityConfig(warmup_bars=0, entry_wait_bars=1, max_holding_bars=2))
    assert result.resolution is ScenarioResolution.UNRESOLVED
    assert result.active_end_index == 2
    assert "max_holding_bars" in result.reason


def test_unavailable_missing_reference_and_range_scenarios_are_retained():
    data = bars([(100, 101, 99, 100), (100, 101, 99, 100)])
    unavailable = resolve_scenario(scenario(status=ScenarioStatus.UNAVAILABLE), data, decision_index=0)
    assert unavailable.resolution is ScenarioResolution.UNAVAILABLE
    assert "UNAVAILABLE" in unavailable.reason and "test reason" in unavailable.reason
    missing = resolve_scenario(scenario(status=ScenarioStatus.WATCHLIST, targets=()),
                               data, decision_index=0)
    assert missing.resolution is ScenarioResolution.INSUFFICIENT_REFERENCES
    assert "target reference" in missing.reason
    range_result = resolve_scenario(
        scenario(kind=ScenarioKind.RANGE, status=ScenarioStatus.WATCHLIST,
                 entry=(99, 101), stop=None, targets=()),
        data, decision_index=0,
    )
    assert range_result.resolution is ScenarioResolution.RANGE_NOT_EVALUATED
    assert "Range watchlist" in range_result.reason


def _small_candles(count=25):
    out = []
    price = 2000.0
    for index in range(count):
        cycle = index % 8
        close = price + (0.3 if cycle < 4 else -0.25)
        open_ = price
        high = max(open_, close) + 0.15
        low = min(open_, close) - 0.15
        price = close
        out.append(Candle("XAUUSD", Timeframe.M15, START + timedelta(minutes=15 * index),
                          open_, high, low, close, 10, provider="synthetic"))
    return out


def test_track_scenarios_retains_all_records_and_flags_overlaps():
    candles = _small_candles(25)
    analysis_config = MultiTimeframeConfig(
        timeframes=(Timeframe.M15,), ema_periods=(5, 10), rsi_period=5, atr_period=5,
        level_config=LevelConfig(atr_period=5, left_bars=2, right_bars=2, reaction_bars=1,
                                 min_touches=2, price_tolerance=0.5, min_reaction_atr=0.1),
        zone_config=ZoneConfig(atr_period=5, departure_window=2, min_departure_atr=0.3,
                               max_body_ratio=0.3, max_base_range_atr=0.2),
    )
    as_of = candles[-1].timestamp + timedelta(minutes=15)
    report = track_scenarios(
        {Timeframe.M15: candles}, symbol="XAUUSD", as_of=as_of, timeframe=Timeframe.M15,
        analysis_config=analysis_config, scenario_config=ScenarioConfig(Timeframe.M15),
        quality_config=ScenarioQualityConfig(warmup_bars=8, entry_wait_bars=2, max_holding_bars=3),
    )
    decision_bars = 25 - 8
    assert report.total_scenarios == decision_bars * 3
    assert len(report.records) == report.total_scenarios
    assert sum(count for _, count in report.status_counts) == report.total_scenarios
    assert sum(count for _, count in report.outcome_counts) == report.total_scenarios
    assert report.independent_count + report.overlapping_count == report.total_scenarios
    assert report.overlapping_count > 0
    assert report.independent_count < report.total_scenarios
    # Every generated scenario kind at every decision bar is retained, including failures/unavailable.
    assert {record.scenario.kind for record in report.records} == set(ScenarioKind)
    assert {record.decision_bar_index for record in report.records} == set(range(8, 25))
    assert sum(count for _, count in report.independent_outcome_counts) == report.independent_count
    outcomes = dict(report.outcome_counts)
    statuses = dict(report.status_counts)
    assert sum(statuses.values()) == report.total_scenarios
    assert sum(outcomes.values()) == report.total_scenarios
    # Overlap flags are consistent: an independent record has no overlapping earlier record.
    for index, record in enumerate(report.records):
        if record.overlapping_earlier:
            assert any(
                earlier.active_start_index <= record.active_end_index
                and record.active_start_index <= earlier.active_end_index
                for earlier in report.records[:index]
            )
        else:
            assert not any(
                earlier.active_start_index <= record.active_end_index
                and record.active_start_index <= earlier.active_end_index
                for earlier in report.records[:index]
            )
    assert any("non-independent" in warning for warning in report.warnings)


def test_track_scenarios_insufficient_history_is_explicit():
    candles = _small_candles(5)
    as_of = candles[-1].timestamp + timedelta(minutes=15)
    report = track_scenarios(
        {Timeframe.M15: candles}, symbol="XAUUSD", as_of=as_of, timeframe=Timeframe.M15,
        analysis_config=MultiTimeframeConfig(timeframes=(Timeframe.M15,), ema_periods=(5, 10),
                                             rsi_period=5, atr_period=5),
        scenario_config=ScenarioConfig(Timeframe.M15),
        quality_config=ScenarioQualityConfig(warmup_bars=8),
    )
    assert report.records == ()
    assert report.total_scenarios == 0
    assert any("Insufficient closed history" in warning for warning in report.warnings)

