"""Explainable market scenarios; outputs are analytical, never execution instructions."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from typing import Sequence

from gold_intelligence.market_data.models import Timeframe

from .multi_timeframe_models import (
    Availability, Direction, EvidenceItem, Freshness, MultiTimeframeReport,
    SummaryState, TimeframeAnalysis,
)
from .structure import BreakKind, StructureBias, StructureBreak, SwingKind
from .levels import PriceLevel
from .zones import SupplyDemandZone, ZoneDirection, ZoneFreshness


class ScenarioKind(str, Enum):
    BULLISH = "BULLISH"
    BEARISH = "BEARISH"
    RANGE = "NEUTRAL_RANGE"


class ScenarioStatus(str, Enum):
    UNAVAILABLE = "UNAVAILABLE"
    WATCHLIST = "WATCHLIST"
    TRIGGERED = "TRIGGERED"


@dataclass(frozen=True, slots=True)
class PriceReference:
    kind: str
    timeframe: Timeframe
    low: float
    high: float
    source_timestamp: datetime
    available_at: datetime
    explanation: str


@dataclass(frozen=True, slots=True)
class MarketScenario:
    kind: ScenarioKind
    status: ScenarioStatus
    direction: Direction
    analysis_timestamp: datetime
    decision_timeframe: Timeframe
    rationale: str
    entry_conditions: str
    entry_reference: PriceReference | None
    invalidation_conditions: str
    stop_loss_reference: PriceReference | None
    target_references: tuple[PriceReference, ...]
    risk_reward: float | None
    expiration_conditions: str
    supporting_evidence_ids: tuple[str, ...]
    conflicting_evidence_ids: tuple[str, ...]
    failure_reasons: tuple[str, ...]
    disclaimer: str = "Analytical scenario only; not a prediction, recommendation, or trade instruction."


@dataclass(frozen=True, slots=True)
class ScenarioConfig:
    decision_timeframe: Timeframe = Timeframe.M15
    max_break_age_bars: int = 5
    max_targets: int = 3

    def __post_init__(self) -> None:
        if self.max_break_age_bars < 1 or self.max_targets < 1:
            raise ValueError("break age and target count must be positive")


def generate_scenarios(
    report: MultiTimeframeReport,
    *,
    config: ScenarioConfig = ScenarioConfig(),
) -> tuple[MarketScenario, MarketScenario, MarketScenario]:
    """Build bullish, bearish, and range scenarios from existing analysis only.

    It uses a configured decision timeframe without substituting another one.
    Entry/stop/target references must be observed levels/zones or a source
    candle. No price is extrapolated. Conflicted summary evidence prevents a
    scenario from being marked TRIGGERED.
    """
    analysis = next((item for item in report.timeframes if item.timeframe is config.decision_timeframe), None)
    evidence = [item for item in report.evidence if item.eligible_for_confluence]
    if analysis is None or analysis.availability in (Availability.MISSING, Availability.INVALID, Availability.INSUFFICIENT) or analysis.freshness is not Freshness.FRESH or analysis.latest_close is None or analysis.latest_closed_at is None:
        reason = f"Decision timeframe {config.decision_timeframe.value} is missing, invalid, insufficient, or stale."
        return tuple(_unavailable(kind, report, config, reason) for kind in ScenarioKind)  # type: ignore[return-value]

    bullish = _directional_scenario(ScenarioKind.BULLISH, Direction.BULLISH, analysis, report, evidence, config)
    bearish = _directional_scenario(ScenarioKind.BEARISH, Direction.BEARISH, analysis, report, evidence, config)
    range_scenario = _range_scenario(analysis, report, evidence, config)
    return bullish, bearish, range_scenario


def _directional_scenario(kind: ScenarioKind, direction: Direction, analysis: TimeframeAnalysis,
                          report: MultiTimeframeReport, evidence: Sequence[EvidenceItem],
                          config: ScenarioConfig) -> MarketScenario:
    levels = analysis.levels
    zones = analysis.zones
    close = analysis.latest_close
    supporting = tuple(item.evidence_id for item in evidence if item.direction is direction)
    conflicting = tuple(item.evidence_id for item in evidence if item.direction is not direction)
    references: list[PriceReference] = []
    stop: PriceReference | None = None
    targets: list[PriceReference] = []
    if levels is not None and zones is not None:
        if direction is Direction.BULLISH:
            for zone in zones.confirmed_zones:
                if zone.direction is ZoneDirection.DEMAND and zone.freshness is not ZoneFreshness.INVALIDATED and zone.low <= close:
                    references.append(_zone_ref(zone, "DEMAND_ENTRY"))
            for level in levels.supports:
                if level.price <= close:
                    references.append(_level_ref(level, "SUPPORT_ENTRY"))
            for zone in zones.confirmed_zones:
                if zone.direction is ZoneDirection.DEMAND and zone.freshness is not ZoneFreshness.INVALIDATED:
                    targets.append(_zone_edge_ref(zone, "DEMAND_ZONE_STOP", zone.low))
            targets.extend(_level_ref(level, "LOWER_SUPPORT_STOP") for level in levels.supports)
            for swing in (analysis.structure.confirmed_swings if analysis.structure else ()):
                if swing.kind is SwingKind.LOW:
                    targets.append(PriceReference("CONFIRMED_SWING_LOW_STOP", analysis.timeframe,
                                                  swing.price, swing.price, swing.candle_timestamp,
                                                  swing.confirmed_at or swing.candle_timestamp,
                                                  "Confirmed lower swing low used as an invalidation reference."))
            targets.extend(_level_ref(level, "RESISTANCE_TARGET") for level in levels.resistances)
            targets.extend(_zone_ref(zone, "SUPPLY_TARGET") for zone in zones.confirmed_zones
                           if zone.direction is ZoneDirection.SUPPLY and zone.freshness is not ZoneFreshness.INVALIDATED)
        else:
            for zone in zones.confirmed_zones:
                if zone.direction is ZoneDirection.SUPPLY and zone.freshness is not ZoneFreshness.INVALIDATED and zone.high >= close:
                    references.append(_zone_ref(zone, "SUPPLY_ENTRY"))
            for level in levels.resistances:
                if level.price >= close:
                    references.append(_level_ref(level, "RESISTANCE_ENTRY"))
            for zone in zones.confirmed_zones:
                if zone.direction is ZoneDirection.SUPPLY and zone.freshness is not ZoneFreshness.INVALIDATED:
                    targets.append(_zone_edge_ref(zone, "SUPPLY_ZONE_STOP", zone.high))
            targets.extend(_level_ref(level, "UPPER_RESISTANCE_STOP") for level in levels.resistances)
            for swing in (analysis.structure.confirmed_swings if analysis.structure else ()):
                if swing.kind is SwingKind.HIGH:
                    targets.append(PriceReference("CONFIRMED_SWING_HIGH_STOP", analysis.timeframe,
                                                  swing.price, swing.price, swing.candle_timestamp,
                                                  swing.confirmed_at or swing.candle_timestamp,
                                                  "Confirmed upper swing high used as an invalidation reference."))
            targets.extend(_level_ref(level, "SUPPORT_TARGET") for level in levels.supports)
            targets.extend(_zone_ref(zone, "DEMAND_TARGET") for zone in zones.confirmed_zones
                           if zone.direction is ZoneDirection.DEMAND and zone.freshness is not ZoneFreshness.INVALIDATED)

    entry = min(references, key=lambda ref: abs(close - _entry_edge(ref, direction))) if references else None
    # Separate target candidates from stop candidates; only source-derived prices are eligible.
    stop_candidates = [ref for ref in targets if "STOP" in ref.kind]
    target_candidates = [ref for ref in targets if "TARGET" in ref.kind]
    if direction is Direction.BULLISH:
        valid_stops = [ref for ref in stop_candidates if entry and ref.high < entry.high]
        stop = max(valid_stops, key=lambda ref: ref.high) if valid_stops else None
        target_candidates = [ref for ref in target_candidates if entry and ref.low > entry.high]
        target_candidates.sort(key=lambda ref: ref.low)
    else:
        valid_stops = [ref for ref in stop_candidates if entry and ref.low > entry.low]
        stop = min(valid_stops, key=lambda ref: ref.low) if valid_stops else None
        target_candidates = [ref for ref in target_candidates if entry and ref.high < entry.low]
        target_candidates.sort(key=lambda ref: ref.high, reverse=True)
    targets_out = tuple(target_candidates[:config.max_targets])
    risk_reward = _risk_reward(direction, entry, stop, targets_out[0] if targets_out else None)

    break_event = _recent_break(analysis, direction, report.as_of, config.max_break_age_bars)
    support_ids = tuple(item.evidence_id for item in evidence if item.direction is direction)
    conflict_ids = tuple(item.evidence_id for item in evidence if item.direction is not direction)
    failure: list[str] = []
    if report.summary.state is SummaryState.MIXED:
        failure.append("Multi-timeframe evidence is conflicted; scenario cannot be marked triggered.")
    if not supporting:
        failure.append("No eligible multi-timeframe evidence supports this direction.")
    if entry is None:
        failure.append("No confirmed source-derived entry level or zone is available on the decision timeframe.")
    if stop is None:
        failure.append("No technically sourced invalidation/stop reference is available beyond the entry area.")
    if not targets_out:
        failure.append("No opposing confirmed level/zone target is available; risk/reward is not calculated.")
    triggered = break_event is not None and report.summary.state is not SummaryState.MIXED
    if not triggered and break_event is None:
        failure.append(f"No recent confirmed {direction.value.lower()} BOS/CHoCH; setup remains conditional.")

    if not supporting or entry is None:
        status = ScenarioStatus.UNAVAILABLE
    elif triggered:
        status = ScenarioStatus.TRIGGERED
    else:
        status = ScenarioStatus.WATCHLIST
    break_text = (f"Recent confirmed {break_event.kind.value} at {break_event.level:g} on {analysis.timeframe.value}."
                  if break_event else f"Wait for a confirmed {direction.value.lower()} BOS/CHoCH on {analysis.timeframe.value}.")
    entry_text = (f"Observe price at source-derived {entry.kind} [{entry.low:g}, {entry.high:g}]; {break_text}"
                  if entry else break_text)
    invalidation = (f"Close beyond stop reference {stop.high if direction is Direction.BULLISH else stop.low:g}."
                    if stop else "Cancel if the selected source level/zone is invalidated or the decision timeframe becomes stale.")
    rationale = f"{direction.value.title()} scenario is based on {len(supporting)} supporting evidence item(s) and {len(conflicting)} opposing item(s)."
    if conflicting:
        rationale += " Opposing evidence is preserved; this remains conditional."
    return MarketScenario(
        kind, status, direction, report.as_of, analysis.timeframe, rationale,
        entry_text, entry, invalidation, stop, targets_out, risk_reward,
        f"Expires after {config.max_break_age_bars} decision-timeframe bars without confirmation, on source invalidation, or when data is stale.",
        support_ids, conflict_ids, tuple(failure),
    )


def _range_scenario(analysis: TimeframeAnalysis, report: MultiTimeframeReport,
                    evidence: Sequence[EvidenceItem], config: ScenarioConfig) -> MarketScenario:
    close = analysis.latest_close
    support = min((level for level in (analysis.levels.supports if analysis.levels else ()) if level.price <= close),
                  key=lambda level: close - level.price, default=None)
    resistance = min((level for level in (analysis.levels.resistances if analysis.levels else ()) if level.price >= close),
                     key=lambda level: level.price - close, default=None)
    bulls = tuple(item.evidence_id for item in evidence if item.direction is Direction.BULLISH)
    bears = tuple(item.evidence_id for item in evidence if item.direction is Direction.BEARISH)
    valid = (report.summary.state is SummaryState.NEUTRAL and support is not None and resistance is not None
             and support.price < resistance.price)
    entry = None
    targets: tuple[PriceReference, ...] = ()
    failure: list[str] = []
    if valid:
        entry = PriceReference("CONFIRMED_RANGE", analysis.timeframe, support.price, resistance.price,
                               support.touches[-1].pivot_timestamp,
                               max(support.last_confirmation_timestamp, resistance.last_confirmation_timestamp),
                               "Observed range bounded by confirmed support and resistance; not an order entry.")
        targets = (_level_ref(resistance, "RANGE_OPPOSITE_BOUNDARY"),)
    else:
        if report.summary.state is not SummaryState.NEUTRAL:
            failure.append("Multi-timeframe summary is not neutral; a range premise is not asserted.")
        if support is None or resistance is None:
            failure.append("Both confirmed support and resistance are required to define a range.")
        elif support.price >= resistance.price:
            failure.append("Support and resistance do not form an ordered range.")
    return MarketScenario(
        ScenarioKind.RANGE, ScenarioStatus.WATCHLIST if valid else ScenarioStatus.UNAVAILABLE,
        Direction.NEUTRAL, report.as_of, analysis.timeframe,
        "A neutral range is considered only when the multi-timeframe state is neutral and confirmed boundaries contain the last close." if valid
        else "No confirmed neutral range is established.",
        "Watch for a closed-candle reaction at a confirmed range boundary; no entry is triggered.",
        entry,
        "Cancel the range premise on a closed-candle break beyond either confirmed boundary.",
        None, targets, None,
        "Expires on a confirmed boundary break, stale decision-timeframe data, or loss of neutral multi-timeframe state.",
        tuple(item.evidence_id for item in evidence if item.direction is Direction.NEUTRAL),
        bulls + bears, tuple(failure),
    )


def _recent_break(analysis: TimeframeAnalysis, direction: Direction, as_of: datetime,
                  max_age_bars: int) -> StructureBreak | None:
    if analysis.structure is None:
        return None
    wanted = StructureBias.BULLISH if direction is Direction.BULLISH else StructureBias.BEARISH
    for event in reversed(analysis.structure.breaks):
        age = (as_of - event.confirmed_at).total_seconds()
        if event.direction is wanted and 0 <= age <= max_age_bars * analysis.timeframe.seconds:
            return event
    return None


def _entry_edge(reference: PriceReference, direction: Direction) -> float:
    return reference.high if direction is Direction.BULLISH else reference.low


def _risk_reward(direction: Direction, entry: PriceReference | None, stop: PriceReference | None,
                 target: PriceReference | None) -> float | None:
    if entry is None or stop is None or target is None:
        return None
    if direction is Direction.BULLISH:
        entry_price = entry.high
        risk = entry_price - stop.high
        reward = target.low - entry_price
    else:
        entry_price = entry.low
        risk = stop.low - entry_price
        reward = entry_price - target.high
    if risk <= 0 or reward <= 0:
        return None
    return reward / risk


def _level_ref(level: PriceLevel, kind: str) -> PriceReference:
    last_touch = level.touches[-1]
    return PriceReference(kind, level.timeframe, level.price, level.price,
                          last_touch.pivot_timestamp, level.last_confirmation_timestamp,
                          level.explanation)


def _zone_ref(zone: SupplyDemandZone, kind: str) -> PriceReference:
    return PriceReference(kind, zone.timeframe, zone.low, zone.high,
                          zone.departure_timestamp or zone.base_start_timestamp,
                          zone.confirmation_timestamp or zone.creation_timestamp,
                          zone.explanation)


def _zone_edge_ref(zone: SupplyDemandZone, kind: str, price: float) -> PriceReference:
    return PriceReference(kind, zone.timeframe, price, price,
                          zone.departure_timestamp or zone.base_start_timestamp,
                          zone.confirmation_timestamp or zone.creation_timestamp,
                          f"Zone invalidation boundary from detected zone [{zone.low:g}, {zone.high:g}].")


def _unavailable(kind: ScenarioKind, report: MultiTimeframeReport,
                 config: ScenarioConfig, reason: str) -> MarketScenario:
    direction = Direction.NEUTRAL if kind is ScenarioKind.RANGE else Direction.BULLISH if kind is ScenarioKind.BULLISH else Direction.BEARISH
    return MarketScenario(
        kind, ScenarioStatus.UNAVAILABLE, direction, report.as_of, config.decision_timeframe,
        reason, "No entry condition can be evaluated without fresh decision-timeframe data.",
        None, "No invalidation can be calculated.", None, (), None,
        "Unavailable until valid, fresh candles exist for the configured timeframe.",
        (), (), (reason,),
    )
