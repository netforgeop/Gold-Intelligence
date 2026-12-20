"""Point-in-time scenario tracking and subsequent outcome measurement.

Every generated scenario is recorded, including UNAVAILABLE scenarios and
scenarios with missing references. Target/invalidation resolution uses closed
decision candles after the scenario timestamp with conservative same-candle
ordering. Overlapping active windows are flagged and excluded from independent
observation counts; they are never silently discarded.
"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
from enum import Enum
from typing import Mapping, Sequence

from gold_intelligence.market_data.models import Candle, Timeframe
from .backtest import _close_time, _validate_source
from .multi_timeframe import MultiTimeframeConfig, analyze_multi_timeframe
from .multi_timeframe_models import Direction
from .scenarios import (
    MarketScenario, ScenarioConfig, ScenarioKind, ScenarioStatus, generate_scenarios,
)


class ScenarioResolution(str, Enum):
    TARGET_FIRST = "TARGET_FIRST"
    INVALIDATION_FIRST = "INVALIDATION_FIRST"
    UNRESOLVED = "UNRESOLVED"
    NOT_ENTERED = "NOT_ENTERED"
    UNAVAILABLE = "UNAVAILABLE"
    INSUFFICIENT_REFERENCES = "INSUFFICIENT_REFERENCES"
    RANGE_NOT_EVALUATED = "RANGE_NOT_EVALUATED"


_RESOLUTION_ORDER = tuple(ScenarioResolution)
_STATUS_ORDER = (ScenarioStatus.UNAVAILABLE, ScenarioStatus.WATCHLIST, ScenarioStatus.TRIGGERED)


@dataclass(frozen=True, slots=True)
class ScenarioQualityConfig:
    warmup_bars: int = 200
    entry_wait_bars: int = 5
    max_holding_bars: int = 20

    def __post_init__(self) -> None:
        if self.warmup_bars < 0:
            raise ValueError("warmup_bars must be non-negative")
        if self.entry_wait_bars < 1 or self.max_holding_bars < 1:
            raise ValueError("entry_wait_bars and max_holding_bars must be positive")


@dataclass(frozen=True, slots=True)
class ResolvedScenario:
    resolution: ScenarioResolution
    resolution_timestamp: datetime | None
    bars_to_resolution: int | None
    resolution_price: float | None
    reason: str
    active_start_index: int
    active_end_index: int


@dataclass(frozen=True, slots=True)
class ScenarioQualityRecord:
    decision_timeframe: Timeframe
    decision_bar_index: int
    decision_timestamp: datetime
    scenario: MarketScenario
    active_start_index: int
    active_end_index: int
    resolution: ScenarioResolution
    resolution_timestamp: datetime | None = None
    bars_to_resolution: int | None = None
    resolution_price: float | None = None
    reason: str = ""
    overlapping_earlier: bool = False
    overlap_group: int = 0


@dataclass(frozen=True, slots=True)
class ScenarioQualityReport:
    symbol: str
    timeframe: Timeframe
    as_of: datetime
    records: tuple[ScenarioQualityRecord, ...]
    total_scenarios: int
    status_counts: tuple[tuple[str, int], ...]
    outcome_counts: tuple[tuple[str, int], ...]
    independent_count: int
    independent_outcome_counts: tuple[tuple[str, int], ...]
    overlapping_count: int
    directional_resolved_count: int
    independent_directional_resolved_count: int
    target_first_fraction_of_resolved: float | None
    independent_target_first_fraction_of_resolved: float | None
    average_time_to_resolution_bars: float | None
    warnings: tuple[str, ...]


def resolve_scenario(
    scenario: MarketScenario,
    closed_candles: Sequence[Candle],
    *,
    decision_index: int,
    config: ScenarioQualityConfig = ScenarioQualityConfig(),
) -> ResolvedScenario:
    """Measure target vs invalidation outcome for one scenario after its decision bar.

    Bars after ``decision_index`` are future outcome observations only; the
    scenario references themselves are assumed already built from data up to
    ``decision_index``. OHLC price-level checks are BID-based and exclude spread,
    slippage and commission. Stop/invalidation is checked before target on the
    entry bar and every later bar; a target-only touch on the entry bar is
    ignored. ``bars_to_resolution`` is the decision-timeframe bar index distance
    from the decision bar to the resolution bar. The resolution timestamp is the
    close time of the resolution candle.
    """
    if not closed_candles:
        raise ValueError("closed_candles must be non-empty")
    if not 0 <= decision_index < len(closed_candles):
        raise ValueError("decision_index is outside closed_candles")
    available_end = len(closed_candles) - 1
    decision_candle = closed_candles[decision_index]
    if not isinstance(decision_candle, Candle) or decision_candle.timeframe is not scenario.decision_timeframe:
        raise ValueError("closed_candles timeframe does not match scenario.decision_timeframe")
    timeframe = scenario.decision_timeframe
    decision_time = _close_time(decision_candle)

    def close_time_at(index: int) -> datetime:
        return closed_candles[index].timestamp + timedelta(seconds=timeframe.seconds)

    if scenario.status is ScenarioStatus.UNAVAILABLE:
        reasons = "; ".join(scenario.failure_reasons) or "scenario marked UNAVAILABLE"
        return ResolvedScenario(
            ScenarioResolution.UNAVAILABLE, None, None, None,
            f"Scenario is UNAVAILABLE: {reasons}",
            decision_index, decision_index,
        )
    if scenario.kind is ScenarioKind.RANGE:
        if scenario.entry_reference is None:
            return ResolvedScenario(
                ScenarioResolution.INSUFFICIENT_REFERENCES, None, None, None,
                "Range scenario has no entry range reference; recorded without evaluation.",
                decision_index, decision_index,
            )
        horizon_end = min(available_end, decision_index + config.entry_wait_bars + config.max_holding_bars)
        return ResolvedScenario(
            ScenarioResolution.RANGE_NOT_EVALUATED, None, None, None,
            "Range watchlist is recorded but has no directional stop/target resolution rule; excluded from directional outcome counts.",
            decision_index, horizon_end,
        )
    missing: list[str] = []
    if scenario.entry_reference is None:
        missing.append("entry reference")
    if scenario.stop_loss_reference is None:
        missing.append("stop/invalidation reference")
    if not scenario.target_references:
        missing.append("target reference")
    if missing:
        return ResolvedScenario(
            ScenarioResolution.INSUFFICIENT_REFERENCES, None, None, None,
            "Cannot resolve scenario: missing " + ", ".join(missing) + ".",
            decision_index, decision_index,
        )
    if scenario.direction not in (Direction.BULLISH, Direction.BEARISH):
        return ResolvedScenario(
            ScenarioResolution.INSUFFICIENT_REFERENCES, None, None, None,
            "Cannot resolve scenario: direction is not directional.",
            decision_index, decision_index,
        )
    bullish = scenario.direction is Direction.BULLISH
    entry_ref = scenario.entry_reference
    stop_ref = scenario.stop_loss_reference
    target_ref = scenario.target_references[0]
    stop_level = stop_ref.high if bullish else stop_ref.low
    target_level = target_ref.low if bullish else target_ref.high

    entry_search_end = min(available_end, decision_index + config.entry_wait_bars)
    entry_index: int | None = None
    for index in range(decision_index + 1, entry_search_end + 1):
        candle = closed_candles[index]
        if candle.low <= entry_ref.high and candle.high >= entry_ref.low:
            entry_index = index
            break
    if entry_index is None:
        reason = ("Entry reference was not touched within entry_wait_bars after the decision bar."
                  if entry_search_end == decision_index + config.entry_wait_bars
                  else "Entry reference was not touched before available data ended.")
        return ResolvedScenario(
            ScenarioResolution.NOT_ENTERED, None, None, None, reason,
            decision_index, entry_search_end,
        )
    horizon_end = min(available_end, entry_index + config.max_holding_bars - 1)
    for index in range(entry_index, horizon_end + 1):
        candle = closed_candles[index]
        if bullish:
            stop_hit = candle.low <= stop_level
            target_hit = candle.high >= target_level
        else:
            stop_hit = candle.high >= stop_level
            target_hit = candle.low <= target_level
        if stop_hit:
            return ResolvedScenario(
                ScenarioResolution.INVALIDATION_FIRST, close_time_at(index),
                index - decision_index, stop_level,
                "Stop/invalidation level touched first (conservative when both levels touch the same candle).",
                decision_index, index,
            )
        if index == entry_index:
            continue
        if target_hit:
            return ResolvedScenario(
                ScenarioResolution.TARGET_FIRST, close_time_at(index),
                index - decision_index, target_level,
                "First target reference touched after entry.",
                decision_index, index,
            )
    if horizon_end >= entry_index + config.max_holding_bars - 1:
        reason = "Neither target nor invalidation was touched within max_holding_bars after entry."
    else:
        reason = "Available data ended before the scenario resolved."
    return ResolvedScenario(
        ScenarioResolution.UNRESOLVED, None, None, None, reason,
        decision_index, horizon_end,
    )


def track_scenarios(
    candles_by_timeframe: Mapping[Timeframe, Sequence[Candle]], *,
    symbol: str,
    as_of: datetime,
    timeframe: Timeframe,
    analysis_config: MultiTimeframeConfig = MultiTimeframeConfig(),
    scenario_config: ScenarioConfig = ScenarioConfig(),
    quality_config: ScenarioQualityConfig = ScenarioQualityConfig(),
) -> ScenarioQualityReport:
    """Generate scenarios at every closed decision bar and track their outcomes.

    Each decision bar receives only candle prefixes closed at that decision time.
    Future closed candles are used only to observe the subsequent outcome of an
    already-generated scenario. All generated scenarios are retained, including
    UNAVAILABLE, missing-reference, failed/not-entered, unresolved and
    overlapping observations.
    """
    if as_of.tzinfo is None:
        raise ValueError("as_of must be timezone-aware")
    if not symbol:
        raise ValueError("symbol must be non-empty")
    if timeframe not in analysis_config.timeframes:
        raise ValueError("timeframe must be included in analysis_config.timeframes")
    cutoff = as_of.astimezone(timezone.utc)
    stream = candles_by_timeframe.get(timeframe) or ()
    if not stream:
        warning = f"No candle data was supplied for decision timeframe {timeframe.value}."
        return _empty_report(symbol, timeframe, cutoff, [warning])
    _validate_source(stream, symbol, timeframe)
    for key, source in candles_by_timeframe.items():
        if source and key is not timeframe:
            _validate_source(source, symbol, key)
    closed = [candle for candle in stream if _close_time(candle) <= cutoff]
    warnings: list[str] = []
    if len(closed) <= quality_config.warmup_bars:
        warnings.append(
            f"Insufficient closed history for scenario quality on {timeframe.value}: {len(closed)} closed bars; "
            f"need at least {quality_config.warmup_bars + 1} closed bars to generate a decision scenario."
        )
        return _empty_report(symbol, timeframe, cutoff, warnings)
    records: list[ScenarioQualityRecord] = []
    scenario_settings = replace(scenario_config, decision_timeframe=timeframe)
    for index in range(quality_config.warmup_bars, len(closed)):
        decision_time = _close_time(closed[index])
        pinned: dict[Timeframe, Sequence[Candle]] = {}
        for key, source in candles_by_timeframe.items():
            if not source:
                continue
            if key is timeframe:
                pinned[key] = closed[:index + 1]
            else:
                pinned[key] = [
                    candle for candle in source
                    if candle.timestamp + timedelta(seconds=candle.timeframe.seconds) <= decision_time
                ]
        report = analyze_multi_timeframe(pinned, symbol=symbol, as_of=decision_time, config=analysis_config)
        scenarios = generate_scenarios(report, config=scenario_settings)
        for scenario in scenarios:
            resolved = resolve_scenario(
                scenario, closed, decision_index=index, config=quality_config,
            )
            records.append(ScenarioQualityRecord(
                timeframe, index, decision_time, scenario,
                resolved.active_start_index, resolved.active_end_index,
                resolved.resolution, resolved.resolution_timestamp,
                resolved.bars_to_resolution, resolved.resolution_price, resolved.reason,
            ))
    annotated: list[ScenarioQualityRecord] = []
    intervals: list[tuple[int, int, int]] = []
    next_group = 0
    for record in records:
        overlapping_groups = {
            group for start, end, group in intervals
            if record.active_start_index <= end and start <= record.active_end_index
        }
        if overlapping_groups:
            group = min(overlapping_groups)
            overlapping = True
        else:
            group = next_group
            next_group += 1
            overlapping = False
        intervals.append((record.active_start_index, record.active_end_index, group))
        annotated.append(replace(record, overlapping_earlier=overlapping, overlap_group=group))
    records_tuple = tuple(annotated)
    total = len(records_tuple)
    independent_records = tuple(record for record in records_tuple if not record.overlapping_earlier)
    overlapping_count = total - len(independent_records)
    status_counts = _ordered_counts([record.scenario.status for record in records_tuple], _STATUS_ORDER)
    outcome_counts = _ordered_counts([record.resolution for record in records_tuple], _RESOLUTION_ORDER)
    independent_outcome_counts = _ordered_counts(
        [record.resolution for record in independent_records], _RESOLUTION_ORDER,
    )
    resolved = [record for record in records_tuple
                if record.resolution in (ScenarioResolution.TARGET_FIRST, ScenarioResolution.INVALIDATION_FIRST)]
    independent_resolved = [record for record in independent_records
                            if record.resolution in (ScenarioResolution.TARGET_FIRST, ScenarioResolution.INVALIDATION_FIRST)]
    bars = [record.bars_to_resolution for record in resolved if record.bars_to_resolution is not None]
    if overlapping_count:
        warnings.append(
            f"{overlapping_count} scenario observation(s) overlap earlier active windows and are flagged "
            "non-independent; both all-scenario and independent counts are reported."
        )
    if total and independent_records:
        evaluated = sum(1 for record in independent_records
                        if record.resolution in (ScenarioResolution.TARGET_FIRST, ScenarioResolution.INVALIDATION_FIRST))
        if evaluated < 30:
            warnings.append(
                f"Insufficient resolved independent scenario sample: {evaluated} resolved observation(s); "
                "descriptive only, no statistical significance is claimed."
            )
    return ScenarioQualityReport(
        symbol, timeframe, cutoff, records_tuple, total, status_counts, outcome_counts,
        len(independent_records), independent_outcome_counts, overlapping_count,
        len(resolved), len(independent_resolved),
        _target_fraction(resolved), _target_fraction(independent_resolved),
        sum(bars) / len(bars) if bars else None, tuple(warnings),
    )


def _target_fraction(records: Sequence[ScenarioQualityRecord]) -> float | None:
    target = sum(record.resolution is ScenarioResolution.TARGET_FIRST for record in records)
    invalidation = sum(record.resolution is ScenarioResolution.INVALIDATION_FIRST for record in records)
    total = target + invalidation
    return target / total if total else None


def _ordered_counts(values, order) -> tuple[tuple[str, int], ...]:
    counts = Counter(values)
    return tuple((item.value, counts[item]) for item in order)


def _empty_report(
    symbol: str, timeframe: Timeframe, cutoff: datetime, warnings: Sequence[str],
) -> ScenarioQualityReport:
    return ScenarioQualityReport(
        symbol, timeframe, cutoff, (), 0,
        tuple((status.value, 0) for status in _STATUS_ORDER),
        tuple((resolution.value, 0) for resolution in _RESOLUTION_ORDER),
        0,
        tuple((resolution.value, 0) for resolution in _RESOLUTION_ORDER),
        0, 0, 0, None, None, None, tuple(warnings),
    )
