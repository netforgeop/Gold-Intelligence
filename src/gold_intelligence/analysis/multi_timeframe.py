"""Deterministic multi-timeframe orchestration and confluence evidence ledger."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import math
from typing import Mapping, Sequence

from gold_intelligence.market_data.models import Candle, Timeframe
from .indicators import calculate_atr, calculate_ema, calculate_rsi
from .levels import LevelAnalysis, LevelConfig, detect_support_resistance
from .multi_timeframe_models import (
    Availability, Direction, EvidenceConflict, EvidenceItem, Freshness,
    Momentum, MultiTimeframeReport, MultiTimeframeSummary, SummaryState,
    TimeframeAnalysis,
)
from .structure import StructureAnalysis, StructureBias, analyze_structure
from .zones import ZoneAnalysis, ZoneConfig, ZoneFreshness, ZoneDirection, detect_supply_demand


_DEFAULT_TIMEFRAMES = (Timeframe.D1, Timeframe.H4, Timeframe.H1, Timeframe.M30,
                       Timeframe.M15, Timeframe.M5, Timeframe.M1)
_DEFAULT_WEIGHTS = {
    Timeframe.D1: 3.0, Timeframe.H4: 3.0,
    Timeframe.H1: 2.0, Timeframe.M30: 2.0, Timeframe.M15: 2.0,
    Timeframe.M5: 1.0, Timeframe.M1: 1.0,
}


@dataclass(frozen=True, slots=True)
class MultiTimeframeConfig:
    timeframes: tuple[Timeframe, ...] = _DEFAULT_TIMEFRAMES
    ema_periods: tuple[int, ...] = (20, 50, 100, 200)
    rsi_period: int = 14
    atr_period: int = 14
    rsi_positive_threshold: float = 55.0
    rsi_negative_threshold: float = 45.0
    stale_after_periods: float = 3.0
    level_proximity_atr: float = 1.0
    zone_proximity_atr: float = 1.0
    timeframe_weights: tuple[tuple[Timeframe, float], ...] = ()
    level_config: LevelConfig = LevelConfig()
    zone_config: ZoneConfig = ZoneConfig()

    def __post_init__(self) -> None:
        if not self.timeframes:
            raise ValueError("at least one timeframe must be requested")
        if len(set(self.timeframes)) != len(self.timeframes):
            raise ValueError("timeframes must be unique")
        if any(period < 1 for period in self.ema_periods) or not self.ema_periods:
            raise ValueError("EMA periods must be a non-empty sequence of positive integers")
        if len(set(self.ema_periods)) != len(self.ema_periods):
            raise ValueError("EMA periods must be unique")
        if self.rsi_period < 1 or self.atr_period < 1:
            raise ValueError("RSI and ATR periods must be positive")
        if not (0 <= self.rsi_negative_threshold < self.rsi_positive_threshold <= 100):
            raise ValueError("RSI thresholds must satisfy 0 <= negative < positive <= 100")
        if not math.isfinite(self.stale_after_periods) or self.stale_after_periods <= 0:
            raise ValueError("stale_after_periods must be finite and positive")
        for value, label in ((self.level_proximity_atr, "level_proximity_atr"),
                             (self.zone_proximity_atr, "zone_proximity_atr")):
            if not math.isfinite(value) or value < 0:
                raise ValueError(f"{label} must be finite and non-negative")
        if any(not math.isfinite(weight) or weight <= 0 for _, weight in self.timeframe_weights):
            raise ValueError("timeframe weights must be finite and positive")
        if len({tf for tf, _ in self.timeframe_weights}) != len(self.timeframe_weights):
            raise ValueError("timeframe weights must not contain duplicates")

    def weight_for(self, timeframe: Timeframe) -> float:
        return dict(self.timeframe_weights).get(timeframe, _DEFAULT_WEIGHTS.get(timeframe, 1.0))


@dataclass(frozen=True, slots=True)
class _Vote:
    item: EvidenceItem
    weight: float


def analyze_multi_timeframe(
    candles_by_timeframe: Mapping[Timeframe, Sequence[Candle]],
    *,
    symbol: str,
    as_of: datetime,
    config: MultiTimeframeConfig = MultiTimeframeConfig(),
) -> MultiTimeframeReport:
    """Analyze each requested timeframe independently at one explicit UTC cut.

    Missing/invalid/stale streams remain represented in the report. No stream
    is resampled or substituted. The confluence score is a signed weighted
    evidence balance, not a probability or forecast.
    """
    if not symbol.strip():
        raise ValueError("symbol is required")
    if as_of.tzinfo is None:
        raise ValueError("as_of must be timezone-aware")
    cutoff = as_of.astimezone(timezone.utc)
    warnings: list[str] = []
    for supplied in candles_by_timeframe:
        if supplied not in config.timeframes:
            warnings.append(f"Input for unrequested timeframe {supplied!r} was not analyzed.")

    analyses: list[TimeframeAnalysis] = []
    evidence: list[EvidenceItem] = []
    providers: set[str] = set()
    all_votes: list[_Vote] = []
    expected = tuple(config.timeframes)

    for timeframe in expected:
        candles = candles_by_timeframe.get(timeframe)
        if not candles:
            analyses.append(_empty_analysis(timeframe, symbol, cutoff, Availability.MISSING,
                                            "No candle stream was supplied for this timeframe."))
            continue
        try:
            _validate_stream(candles, symbol, timeframe)
            provider = candles[0].provider
            providers.add(provider)
            eligible = [c for c in candles if _close_time(c) <= cutoff]
        except (TypeError, ValueError) as exc:
            analyses.append(_empty_analysis(timeframe, symbol, cutoff, Availability.INVALID, str(exc)))
            continue
        if not eligible:
            analyses.append(_empty_analysis(timeframe, symbol, cutoff, Availability.INSUFFICIENT,
                                            "No candle has closed by as_of." , provider=provider))
            continue

        count = len(eligible)
        first_close = _close_time(eligible[0])
        latest_close_at = _close_time(eligible[-1])
        age = max(0.0, (cutoff - latest_close_at).total_seconds())
        stale = age > timeframe.seconds * config.stale_after_periods
        freshness = Freshness.STALE if stale else Freshness.FRESH
        ema_series = tuple((f"EMA{period}", calculate_ema(eligible, period).values[-1])
                           for period in config.ema_periods)
        ema_map = dict(ema_series)
        rsi = calculate_rsi(eligible, config.rsi_period).values[-1]
        atr = calculate_atr(eligible, config.atr_period).values[-1]
        close = eligible[-1].close
        ema_alignment, trend = _classify_trend(ema_map, close, config.ema_periods)
        momentum = _classify_momentum(rsi, config.rsi_negative_threshold, config.rsi_positive_threshold)
        structure = analyze_structure(eligible, as_of=cutoff)
        level_cfg = config.level_config
        levels = detect_support_resistance(eligible, as_of=cutoff, config=level_cfg)
        zones = detect_supply_demand(eligible, as_of=cutoff, config=config.zone_config)

        component_warnings: list[str] = []
        if any(value is None for _, value in ema_series):
            component_warnings.append("One or more EMA values are unavailable during warm-up.")
        if rsi is None:
            component_warnings.append("RSI is unavailable during warm-up.")
        if atr is None:
            component_warnings.append("ATR is unavailable during warm-up.")
        component_warnings.extend(structure.warnings)
        component_warnings.extend(levels.warnings)
        component_warnings.extend(zones.warnings)
        warmup_markers = (
            "unavailable during warm-up", "Insufficient closed history",
            "lacked warmed-up ATR", "lacked a complete reaction window",
            "skipped while ATR was not warmed up",
        )
        partial_data = any(any(marker in warning for marker in warmup_markers)
                           for warning in component_warnings)
        availability = Availability.PARTIAL if partial_data else Availability.READY
        if stale:
            component_warnings.append(f"Latest closed candle is {age:.0f}s old; evidence is stale by configured policy.")
        analysis = TimeframeAnalysis(
            timeframe, availability, freshness, symbol, provider, cutoff, count,
            eligible[0].timestamp, eligible[-1].timestamp, first_close, latest_close_at,
            close, age, ema_alignment, trend, momentum,
            ema_series, rsi, atr, structure, levels, zones, tuple(component_warnings),
        )
        analyses.append(analysis)

        can_vote = not stale
        timeframe_items = _timeframe_evidence(analysis, config)
        for item in timeframe_items:
            if can_vote and item.eligible_for_confluence and item.direction in (Direction.BULLISH, Direction.BEARISH):
                evidence.append(item)
                all_votes.append(_Vote(item, config.weight_for(timeframe)))
            else:
                reason = ("stale timeframe excluded from active confluence" if stale
                          else item.exclusion_reason or "non-voting audit or neutral evidence")
                evidence.append(EvidenceItem(
                    item.evidence_id, item.timeframe, item.component, item.direction,
                    item.candle_timestamp, item.available_at, item.description,
                    item.reference_value, False, reason,
                ))

    source_conflict = len(providers) > 1
    if source_conflict:
        warnings.append("Multiple provider identities were supplied; cross-provider confluence is suppressed.")
        evidence = [EvidenceItem(
            item.evidence_id, item.timeframe, item.component, item.direction,
            item.candle_timestamp, item.available_at, item.description,
            item.reference_value, False, "provider identities conflict across timeframes",
        ) for item in evidence]
        all_votes = []
    summary = _summarize(analyses, evidence, all_votes, config, source_conflict)
    return MultiTimeframeReport(symbol, cutoff, expected, tuple(analyses), tuple(evidence), summary, tuple(warnings))


def _timeframe_evidence(analysis: TimeframeAnalysis, config: MultiTimeframeConfig) -> list[EvidenceItem]:
    tf = analysis.timeframe
    items: list[EvidenceItem] = []
    if analysis.latest_closed_at is None or analysis.latest_close is None:
        return items
    reference_time = analysis.latest_closed_at
    if analysis.trend in (Direction.BULLISH, Direction.BEARISH):
        items.append(_item(analysis, "trend", analysis.trend, reference_time,
                           f"EMA alignment and last close support {analysis.trend.value.lower()} trend; close={analysis.latest_close:g}.",
                           analysis.latest_close))
    elif analysis.ema_alignment in (Direction.BULLISH, Direction.BEARISH):
        items.append(_item(analysis, "ema_alignment", analysis.ema_alignment, reference_time,
                           f"EMA stack is {analysis.ema_alignment.value.lower()} although the last-close trend filter conflicts.",
                           analysis.latest_close))
        opposite = Direction.BEARISH if analysis.ema_alignment is Direction.BULLISH else Direction.BULLISH
        items.append(_item(analysis, "price_vs_ema20", opposite, reference_time,
                           "Last close is on the opposite side of EMA20 from the EMA stack.",
                           dict(analysis.ema_values).get("EMA20")))
    if analysis.momentum in (Momentum.POSITIVE, Momentum.NEGATIVE):
        direction = Direction.BULLISH if analysis.momentum is Momentum.POSITIVE else Direction.BEARISH
        items.append(_item(analysis, "rsi_momentum", direction, reference_time,
                           f"RSI condition is {analysis.momentum.value.lower()} ({analysis.rsi:.2f}).", analysis.rsi))

    structure = analysis.structure
    if structure is not None:
        if structure.breaks:
            latest_break = structure.breaks[-1]
            direction = Direction.BULLISH if latest_break.direction is StructureBias.BULLISH else Direction.BEARISH
            items.append(_item(analysis, "structure_break", direction, latest_break.confirmed_at,
                               f"Latest confirmed {latest_break.kind.value} at {latest_break.level:g}.",
                               latest_break.level, source_timestamp=latest_break.candle_timestamp))
        # Keep all confirmed swing events in the audit trail, but do not let
        # repeated historical pivots multiply the active structure vote.
        for swing in structure.confirmed_swings:
            if swing.classification is None or swing.confirmed_at is None:
                continue
            classification = swing.classification.value
            direction = _swing_direction(classification)
            if direction is not None:
                items.append(EvidenceItem(
                    f"{tf.value}:swing:{swing.candle_timestamp.isoformat()}:{classification}",
                    tf, "confirmed_swing", direction, swing.candle_timestamp,
                    swing.confirmed_at, f"Confirmed {classification} swing at {swing.price:g}.",
                    swing.price, False, "audit evidence; latest structure break is the active structure vote",
                ))

    if analysis.atr is not None and analysis.atr > 0 and analysis.levels is not None:
        nearby: list[tuple[float, Direction, datetime, str, datetime]] = []
        for level in analysis.levels.supports:
            distance = abs(analysis.latest_close - level.price)
            if distance <= analysis.atr * config.level_proximity_atr:
                nearby.append((distance, Direction.BULLISH, level.last_confirmation_timestamp,
                               f"Nearby support {level.price:g}, {level.touch_count} confirmed touches.",
                               level.touches[-1].pivot_timestamp))
        for level in analysis.levels.resistances:
            distance = abs(analysis.latest_close - level.price)
            if distance <= analysis.atr * config.level_proximity_atr:
                nearby.append((distance, Direction.BEARISH, level.last_confirmation_timestamp,
                               f"Nearby resistance {level.price:g}, {level.touch_count} confirmed touches.",
                               level.touches[-1].pivot_timestamp))
        for side in (Direction.BULLISH, Direction.BEARISH):
            side_levels = [item for item in nearby if item[1] is side]
            if side_levels:
                distance, direction, available, description, source_time = min(
                    side_levels, key=lambda item: (item[0], item[2]))
                component = "nearby_support" if direction is Direction.BULLISH else "nearby_resistance"
                items.append(_item(analysis, component, direction, available,
                                   f"{description} Distance={distance:g}.", analysis.latest_close,
                                   source_timestamp=source_time))

        if analysis.zones is not None:
            relevant = []
            for zone in analysis.zones.confirmed_zones:
                if zone.freshness is ZoneFreshness.INVALIDATED or zone.direction is None:
                    continue
                distance = max(zone.low - analysis.latest_close, 0.0, analysis.latest_close - zone.high)
                if distance <= analysis.atr * config.zone_proximity_atr:
                    direction = Direction.BULLISH if zone.direction is ZoneDirection.DEMAND else Direction.BEARISH
                    available = zone.confirmation_timestamp or zone.creation_timestamp
                    relevant.append((distance, direction, available, zone))
            for side in (Direction.BULLISH, Direction.BEARISH):
                side_zones = [item for item in relevant if item[1] is side]
                if side_zones:
                    distance, direction, available, zone = min(side_zones, key=lambda item: (item[0], item[2]))
                    items.append(_item(analysis, "nearby_zone", direction, available,
                                       f"Nearby confirmed {zone.direction.value.lower()} zone [{zone.low:g}, {zone.high:g}], "
                                       f"freshness={zone.freshness.value}, distance={distance:g}.",
                                       zone.low if direction is Direction.BULLISH else zone.high,
                                       source_timestamp=zone.departure_timestamp or zone.base_start_timestamp))
    return items


def _summarize(
    analyses: Sequence[TimeframeAnalysis], evidence: Sequence[EvidenceItem],
    votes: Sequence[_Vote], config: MultiTimeframeConfig, source_conflict: bool,
) -> MultiTimeframeSummary:
    bullish = sum(v.weight for v in votes if v.item.direction is Direction.BULLISH)
    bearish = sum(v.weight for v in votes if v.item.direction is Direction.BEARISH)
    denominator = bullish + bearish
    conflicts: list[EvidenceConflict] = []
    bulls = [v.item for v in votes if v.item.direction is Direction.BULLISH]
    bears = [v.item for v in votes if v.item.direction is Direction.BEARISH]
    for bull in bulls:
        for bear in bears:
            conflicts.append(EvidenceConflict(
                bull.evidence_id, bear.evidence_id,
                f"Opposing {bull.component} ({bull.timeframe.value}) and {bear.component} ({bear.timeframe.value}) evidence.",
            ))

    stale = tuple(a.timeframe for a in analyses if a.freshness is Freshness.STALE)
    missing = tuple(a.timeframe for a in analyses if a.availability in (Availability.MISSING, Availability.INSUFFICIENT, Availability.INVALID))
    neutral = tuple(a.timeframe for a in analyses if not any(v.item.timeframe is a.timeframe for v in votes))
    if source_conflict:
        state, direction, score = SummaryState.MIXED, Direction.CONFLICTED, None
        explanation = "Provider identities differ across supplied timeframes; combined score withheld. Per-timeframe evidence is retained."
    elif bullish > 0 and bearish > 0:
        state, direction = SummaryState.MIXED, Direction.CONFLICTED
        score = (bullish - bearish) / denominator
        explanation = "Both bullish and bearish evidence are present; no directional summary is forced. Score is descriptive confluence only."
    elif bullish > 0:
        state, direction, score = SummaryState.BULLISH, Direction.BULLISH, 1.0
        explanation = "Eligible evidence is bullish only; agreement is not a prediction or probability."
    elif bearish > 0:
        state, direction, score = SummaryState.BEARISH, Direction.BEARISH, -1.0
        explanation = "Eligible evidence is bearish only; agreement is not a prediction or probability."
    elif any(a.availability in (Availability.READY, Availability.PARTIAL) and a.freshness is Freshness.FRESH for a in analyses):
        state, direction, score = SummaryState.NEUTRAL, Direction.NEUTRAL, 0.0
        explanation = "No eligible directional evidence is available from fresh timeframes."
    else:
        state, direction, score = SummaryState.INSUFFICIENT, Direction.UNKNOWN, None
        explanation = "No ready, fresh timeframe evidence is available."
    return MultiTimeframeSummary(state, direction, score, bullish, bearish, neutral, stale,
                                 missing, tuple(conflicts), source_conflict, explanation)


def _classify_trend(ema_values: Mapping[str, float | None], close: float,
                    periods: Sequence[int]) -> tuple[Direction, Direction]:
    values = [ema_values.get(f"EMA{period}") for period in periods]
    if len(values) < 2 or any(value is None for value in values):
        return Direction.UNKNOWN, Direction.UNKNOWN
    # Interpret the supplied periods in descending order for stack alignment.
    ordered = sorted(zip(periods, values), reverse=True)
    stack = [value for _, value in ordered]
    bullish_stack = all(stack[i] < stack[i + 1] for i in range(len(stack) - 1))
    bearish_stack = all(stack[i] > stack[i + 1] for i in range(len(stack) - 1))
    if bullish_stack:
        alignment = Direction.BULLISH
    elif bearish_stack:
        alignment = Direction.BEARISH
    else:
        return Direction.NEUTRAL, Direction.NEUTRAL
    ema20 = ema_values.get("EMA20")
    if ema20 is None:
        return alignment, Direction.UNKNOWN
    agrees = close >= ema20 if alignment is Direction.BULLISH else close <= ema20
    return alignment, alignment if agrees else Direction.CONFLICTED


def _classify_momentum(rsi: float | None, negative: float, positive: float) -> Momentum:
    if rsi is None:
        return Momentum.UNAVAILABLE
    if rsi > positive:
        return Momentum.POSITIVE
    if rsi < negative:
        return Momentum.NEGATIVE
    return Momentum.NEUTRAL


def _swing_direction(classification: str) -> Direction | None:
    if classification in ("HH", "HL"):
        return Direction.BULLISH
    if classification in ("LH", "LL"):
        return Direction.BEARISH
    return None


def _item(analysis: TimeframeAnalysis, component: str, direction: Direction,
          available_at: datetime, description: str, value: float | None,
          *, source_timestamp: datetime | None = None) -> EvidenceItem:
    stamp = available_at.isoformat()
    evidence_id = f"{analysis.timeframe.value}:{component}:{stamp}"
    excluded = analysis.freshness is Freshness.STALE
    return EvidenceItem(evidence_id, analysis.timeframe, component, direction,
                        source_timestamp or analysis.latest_candle_timestamp or available_at, available_at,
                        description, value, not excluded,
                        "stale timeframe excluded from active confluence" if excluded else None)


def _empty_analysis(timeframe: Timeframe, symbol: str, as_of: datetime,
                    availability: Availability, warning: str,
                    provider: str | None = None) -> TimeframeAnalysis:
    return TimeframeAnalysis(
        timeframe, availability, Freshness.UNKNOWN, symbol, provider, as_of, 0,
        None, None, None, None, None, None, Direction.UNKNOWN, Direction.UNKNOWN,
        Momentum.UNAVAILABLE, (), None, None, None, None, None, (warning,),
    )


def _validate_stream(candles: Sequence[Candle], symbol: str, timeframe: Timeframe) -> None:
    previous: Candle | None = None
    for candle in candles:
        if not isinstance(candle, Candle):
            raise TypeError("input stream contains a non-Candle value")
        if candle.symbol != symbol:
            raise ValueError(f"expected symbol {symbol}, received {candle.symbol}")
        if candle.timeframe is not timeframe:
            raise ValueError(f"timeframe key {timeframe.value} contains {candle.timeframe.value} candles")
        if previous is not None:
            if candle.provider != previous.provider:
                raise ValueError("a timeframe stream contains multiple provider identities")
            if candle.timestamp <= previous.timestamp:
                raise ValueError("candles must be strictly chronological without duplicates")
        previous = candle


def _close_time(candle: Candle) -> datetime:
    return candle.timestamp + timedelta(seconds=candle.timeframe.seconds)
