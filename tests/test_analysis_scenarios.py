from dataclasses import replace
from datetime import timedelta

from gold_intelligence.analysis.multi_timeframe import MultiTimeframeConfig, analyze_multi_timeframe
from gold_intelligence.analysis.multi_timeframe_models import (
    Direction, EvidenceItem, Freshness, MultiTimeframeReport, MultiTimeframeSummary, SummaryState,
)
from gold_intelligence.analysis.scenarios import (
    ScenarioConfig, ScenarioKind, ScenarioStatus, generate_scenarios,
)
from gold_intelligence.analysis.levels import LevelAnalysis, LevelTouch, PriceLevel
from gold_intelligence.analysis.structure import BreakKind, StructureAnalysis, StructureBias, StructureBreak
from gold_intelligence.analysis.zones import (
    SupplyDemandZone, ZoneAnalysis, ZoneDirection, ZoneFreshness, ZoneState,
)
from gold_intelligence.market_data.models import Timeframe
from test_analysis_multi_timeframe import AS_OF, stream


def scenario_report(*, summary_state=SummaryState.BULLISH, with_refs=True, with_break=True):
    tf = Timeframe.M15
    base = analyze_multi_timeframe(
        {tf: stream(tf)}, symbol="XAUUSD", as_of=AS_OF,
        config=MultiTimeframeConfig(timeframes=(tf,)),
    )
    item = base.timeframes[0]
    source = item.latest_candle_timestamp
    available = item.latest_closed_at
    support = PriceLevel("XAUUSD", tf, "broker", "SUPPORT", item.latest_close - 5,
                         2, 70.0, available - timedelta(minutes=30), available - timedelta(minutes=1),
                         (LevelTouch(source - timedelta(minutes=30), available - timedelta(minutes=20),
                                     available - timedelta(minutes=1), item.latest_close - 5, 1.5),),
                         "two confirmed support reactions")
    resistance = PriceLevel("XAUUSD", tf, "broker", "RESISTANCE", item.latest_close + 10,
                            2, 70.0, available - timedelta(minutes=30), available - timedelta(minutes=1),
                            (LevelTouch(source - timedelta(minutes=30), available - timedelta(minutes=20),
                                        available - timedelta(minutes=1), item.latest_close + 10, 1.5),),
                            "two confirmed resistance reactions")
    levels = LevelAnalysis("XAUUSD", tf, "broker", AS_OF,
                           (support,) if with_refs else (), (resistance,) if with_refs else (), ())
    zones = ()
    if with_refs:
        demand = SupplyDemandZone("XAUUSD", tf, "broker", ZoneState.CONFIRMED, ZoneDirection.DEMAND,
                                  item.latest_close - 3, item.latest_close - 1,
                                  source - timedelta(minutes=45), source - timedelta(minutes=30),
                                  source - timedelta(minutes=29), available - timedelta(minutes=28),
                                  available - timedelta(minutes=28), 1.8, 0, ZoneFreshness.FRESH, None,
                                  "compact demand base and confirmed bullish departure")
        supply = SupplyDemandZone("XAUUSD", tf, "broker", ZoneState.CONFIRMED, ZoneDirection.SUPPLY,
                                  item.latest_close + 12, item.latest_close + 15,
                                  source - timedelta(minutes=45), source - timedelta(minutes=30),
                                  source - timedelta(minutes=29), available - timedelta(minutes=28),
                                  available - timedelta(minutes=28), 1.8, 0, ZoneFreshness.FRESH, None,
                                  "compact supply base and confirmed bearish departure")
        zones = (demand, supply)
    zone_analysis = ZoneAnalysis("XAUUSD", tf, "broker", AS_OF, zones, (), ())
    events = ()
    if with_break:
        events = (StructureBreak("XAUUSD", tf, "broker", source, 204, available,
                                 StructureBias.BULLISH, BreakKind.BOS, item.latest_close - 1,
                                 source - timedelta(minutes=5), StructureBias.BULLISH),)
    structure = StructureAnalysis("XAUUSD", tf, "broker", AS_OF, item.candle_count,
                                  (), (), events, StructureBias.BULLISH if events else StructureBias.NEUTRAL, ())
    item = replace(item, levels=levels, zones=zone_analysis, structure=structure)
    evidence = (
        EvidenceItem("M15:bull", tf, "trend", Direction.BULLISH, source, available,
                     "bullish trend", item.latest_close, True),
        EvidenceItem("M15:bear", tf, "rsi_momentum", Direction.BEARISH, source, available,
                     "bearish momentum conflict", 40.0, True),
    ) if summary_state is SummaryState.MIXED else (
        EvidenceItem("M15:bull", tf, "trend", Direction.BULLISH, source, available,
                     "bullish trend", item.latest_close, True),
    )
    summary_direction = (Direction.CONFLICTED if summary_state is SummaryState.MIXED else
                         Direction.NEUTRAL if summary_state is SummaryState.NEUTRAL else Direction.BULLISH)
    bull_weight = 1.0 if summary_state is not SummaryState.NEUTRAL else 0.0
    bear_weight = 1.0 if summary_state is SummaryState.MIXED else 0.0
    summary = MultiTimeframeSummary(
        summary_state, summary_direction,
        0.0 if summary_state in (SummaryState.MIXED, SummaryState.NEUTRAL) else 1.0,
        bull_weight, bear_weight, (), (), (), (), False, "test summary",
    )
    return MultiTimeframeReport("XAUUSD", AS_OF, (tf,), (item,), evidence, summary, ())


def test_bullish_scenario_uses_source_zone_and_technical_targets():
    report = scenario_report()
    bullish, bearish, neutral = generate_scenarios(report, config=ScenarioConfig(Timeframe.M15))
    assert bullish.kind is ScenarioKind.BULLISH
    assert bullish.status is ScenarioStatus.TRIGGERED
    assert bullish.entry_reference.kind == "DEMAND_ENTRY"
    assert bullish.stop_loss_reference.kind == "DEMAND_ZONE_STOP"
    assert bullish.target_references[0].kind == "RESISTANCE_TARGET"
    assert bullish.risk_reward is not None and bullish.risk_reward > 0
    assert bullish.supporting_evidence_ids == ("M15:bull",)
    assert "not a prediction" in bullish.disclaimer
    assert bearish.status is ScenarioStatus.UNAVAILABLE
    assert neutral.status is ScenarioStatus.UNAVAILABLE


def test_conflicting_summary_prevents_trigger_and_preserves_opposing_evidence():
    report = scenario_report(summary_state=SummaryState.MIXED)
    bullish, _, _ = generate_scenarios(report, config=ScenarioConfig(Timeframe.M15))
    assert bullish.status is ScenarioStatus.WATCHLIST
    assert bullish.conflicting_evidence_ids == ("M15:bear",)
    assert any("conflicted" in reason for reason in bullish.failure_reasons)


def test_no_refs_or_recent_break_never_forces_entry_or_trigger():
    missing_refs = scenario_report(with_refs=False)
    bullish, _, _ = generate_scenarios(missing_refs, config=ScenarioConfig(Timeframe.M15))
    assert bullish.status is ScenarioStatus.UNAVAILABLE
    assert bullish.entry_reference is None
    no_break = scenario_report(with_break=False)
    bullish, _, _ = generate_scenarios(no_break, config=ScenarioConfig(Timeframe.M15))
    assert bullish.status is ScenarioStatus.WATCHLIST
    assert any("No recent confirmed" in reason for reason in bullish.failure_reasons)


def test_range_watchlist_requires_neutral_summary_and_two_confirmed_bounds():
    report = scenario_report(summary_state=SummaryState.NEUTRAL)
    report = replace(report, evidence=())
    _, _, neutral = generate_scenarios(report, config=ScenarioConfig(Timeframe.M15))
    assert neutral.kind is ScenarioKind.RANGE
    assert neutral.status is ScenarioStatus.WATCHLIST
    assert neutral.direction is Direction.NEUTRAL
    assert neutral.entry_reference.kind == "CONFIRMED_RANGE"
    assert neutral.stop_loss_reference is None
    assert neutral.risk_reward is None


def test_watchlist_without_target_does_not_invent_risk_reward():
    report = scenario_report()
    item = report.timeframes[0]
    levels = replace(item.levels, resistances=())
    zones = replace(item.zones, confirmed_zones=tuple(
        zone for zone in item.zones.confirmed_zones if zone.direction is not ZoneDirection.SUPPLY
    ))
    report = replace(report, timeframes=(replace(item, levels=levels, zones=zones),))
    bullish, _, _ = generate_scenarios(report, config=ScenarioConfig(Timeframe.M15))
    assert bullish.status is ScenarioStatus.TRIGGERED
    assert bullish.target_references == ()
    assert bullish.risk_reward is None
    assert any("No opposing confirmed" in reason for reason in bullish.failure_reasons)


def test_stale_decision_timeframe_returns_unavailable_scenarios():
    report = scenario_report()
    item = replace(report.timeframes[0], freshness=Freshness.STALE)
    report = replace(report, timeframes=(item,))
    scenarios = generate_scenarios(report, config=ScenarioConfig(Timeframe.M15))
    assert all(scenario.status is ScenarioStatus.UNAVAILABLE for scenario in scenarios)


def test_missing_decision_timeframe_is_not_substituted():
    report = scenario_report()
    scenarios = generate_scenarios(report, config=ScenarioConfig(Timeframe.H1))
    assert all(scenario.status is ScenarioStatus.UNAVAILABLE for scenario in scenarios)
    assert all(scenario.decision_timeframe is Timeframe.H1 for scenario in scenarios)
