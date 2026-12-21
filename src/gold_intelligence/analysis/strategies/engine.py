"""Strategy engine: runs independent modules and records agreement and disagreement."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Mapping, Sequence

from gold_intelligence.market_data.models import Candle, Timeframe

from ..multi_timeframe import MultiTimeframeConfig
from ..multi_timeframe_models import (
    Availability, Direction, Freshness, MultiTimeframeReport,
)
from ..regime import RegimeAssessment, classify_regime
from ..structure import StructureBias
from . import (
    breakout, liquidity_sweep, mean_reversion, order_blocks_fvg, supply_demand, trend_following, wyckoff,
)
from .base import Pattern, StrategyConfig, StrategyContext, StrategyResult

STRATEGY_MODULES = (
    trend_following, breakout, liquidity_sweep, order_blocks_fvg,
    supply_demand, mean_reversion, wyckoff,
)


@dataclass(frozen=True, slots=True)
class StrategyEvaluation:
    symbol: str
    timeframe: Timeframe
    as_of: datetime
    regime: RegimeAssessment
    results: tuple[StrategyResult, ...]
    consensus: Direction
    supporting: tuple[str, ...]
    contradicting: tuple[str, ...]
    evidence_quality: str
    quality_score: float
    data_fresh: bool
    higher_timeframe_direction: Direction
    higher_timeframe_weight: float
    explanation: str

    def votes(self) -> tuple[tuple[str, str, float], ...]:
        return tuple(
            (result.strategy, result.direction.value, result.confidence)
            for result in self.results
            if result.applicable and result.direction in (Direction.BULLISH, Direction.BEARISH)
        )


def higher_timeframe_bias(
    report: MultiTimeframeReport, decision_timeframe: Timeframe,
    config: MultiTimeframeConfig,
) -> tuple[Direction, float, str]:
    bull_weight = 0.0
    bear_weight = 0.0
    total_weight = 0.0
    for item in report.timeframes:
        if item.timeframe.seconds <= decision_timeframe.seconds:
            continue
        if item.availability not in (Availability.READY, Availability.PARTIAL) or item.freshness is not Freshness.FRESH:
            continue
        weight = config.weight_for(item.timeframe)
        total_weight += weight
        score = 0
        if item.trend is Direction.BULLISH:
            score += 1
        elif item.trend is Direction.BEARISH:
            score -= 1
        if item.ema_alignment is Direction.BULLISH:
            score += 1
        elif item.ema_alignment is Direction.BEARISH:
            score -= 1
        if item.structure is not None:
            if item.structure.bias is StructureBias.BULLISH:
                score += 1
            elif item.structure.bias is StructureBias.BEARISH:
                score -= 1
        if score >= 2:
            bull_weight += weight
        elif score <= -2:
            bear_weight += weight
    if total_weight <= 0 or (bull_weight == 0 and bear_weight == 0):
        return Direction.UNKNOWN, 0.0, "No fresh higher timeframe provides a directional vote."
    if bull_weight >= bear_weight * 1.5:
        direction = Direction.BULLISH
    elif bear_weight >= bull_weight * 1.5:
        direction = Direction.BEARISH
    else:
        direction = Direction.CONFLICTED
    weight = max(bull_weight, bear_weight) / total_weight
    text = (f"Higher-timeframe votes: bullish weight {bull_weight:.1f}, bearish weight {bear_weight:.1f}, "
            f"total fresh weight {total_weight:.1f}.")
    return direction, round(weight, 3), text


def evaluate_strategies(
    report: MultiTimeframeReport,
    candles_by_timeframe: Mapping[Timeframe, Sequence[Candle]],
    decision_timeframe: Timeframe,
    *,
    as_of: datetime | None = None,
    analysis_config: MultiTimeframeConfig | None = None,
    strategy_config: StrategyConfig | None = None,
) -> StrategyEvaluation:
    config = analysis_config or MultiTimeframeConfig()
    scfg = strategy_config or StrategyConfig()
    cutoff = (as_of or report.as_of).astimezone(timezone.utc)
    try:
        item = report.for_timeframe(decision_timeframe)
    except StopIteration:
        item = None
    stream = tuple(candles_by_timeframe.get(decision_timeframe) or ())
    closed = tuple(
        candle for candle in stream
        if isinstance(candle, Candle)
        and candle.timestamp + timedelta(seconds=decision_timeframe.seconds) <= cutoff
    )
    if item is None:
        return _empty_evaluation(report.symbol, decision_timeframe, cutoff, "Decision timeframe is not part of the report.", stream)
    regime = classify_regime(item, stream, cutoff)
    htf_direction, htf_weight, htf_note = higher_timeframe_bias(report, decision_timeframe, config)
    data_fresh = (
        item.availability in (Availability.READY, Availability.PARTIAL)
        and item.freshness is Freshness.FRESH
        and bool(closed)
        and item.latest_close is not None
    )
    context = StrategyContext(
        symbol=report.symbol, timeframe=decision_timeframe, as_of=cutoff, item=item,
        closed=closed, regime=regime, higher_timeframe_direction=htf_direction, config=scfg,
    )
    results = tuple(module.evaluate(context) for module in STRATEGY_MODULES)
    return _aggregate(report.symbol, decision_timeframe, cutoff, regime, results, data_fresh,
                      htf_direction, htf_weight, htf_note, scfg)


def _aggregate(
    symbol: str, timeframe: Timeframe, as_of: datetime, regime: RegimeAssessment,
    results: tuple[StrategyResult, ...], data_fresh: bool, htf_direction: Direction,
    htf_weight: float, htf_note: str, config: StrategyConfig,
) -> StrategyEvaluation:
    eligible = [r for r in results if r.applicable and r.direction in (Direction.BULLISH, Direction.BEARISH)]
    bull = [r for r in eligible if r.direction is Direction.BULLISH]
    bear = [r for r in eligible if r.direction is Direction.BEARISH]
    bull_score = sum(r.confidence for r in bull)
    bear_score = sum(r.confidence for r in bear)
    consensus = Direction.NEUTRAL
    reason = ""
    if not data_fresh:
        reason = "Decision timeframe is missing, stale or insufficient; no strategy consensus is asserted."
    elif not eligible:
        reason = "No strategy module found applicable evidence on the decision timeframe."
    elif bull_score >= bear_score + 0.15 and bull_score >= config.min_confidence:
        consensus = Direction.BULLISH
    elif bear_score >= bull_score + 0.15 and bear_score >= config.min_confidence:
        consensus = Direction.BEARISH
    else:
        reason = (f"Strategies disagree: bullish score {bull_score:.2f}, bearish score {bear_score:.2f}. "
                  "The conflict is preserved instead of averaged away.")
    supporting: tuple[str, ...] = ()
    contradicting: tuple[str, ...] = ()
    if consensus is Direction.BULLISH:
        supporting = tuple(r.strategy for r in bull)
        contradicting = tuple(r.strategy for r in bear)
    elif consensus is Direction.BEARISH:
        supporting = tuple(r.strategy for r in bear)
        contradicting = tuple(r.strategy for r in bull)
    margin = abs(bull_score - bear_score)
    avg_conf = (sum(r.confidence for r in (bull if consensus is Direction.BULLISH else bear)) /
                max(1, len(bull if consensus is Direction.BULLISH else bear)))
    if consensus is Direction.NEUTRAL:
        quality_score = 0.0
        evidence_quality = "NONE"
    else:
        quality_score = round(max(0.0, min(1.0, 0.5 * margin + 0.5 * avg_conf)), 3)
        if quality_score >= 0.55 and avg_conf >= 0.55:
            evidence_quality = "HIGH"
        elif quality_score >= 0.33:
            evidence_quality = "MEDIUM"
        else:
            evidence_quality = "LOW"
    parts = [reason or f"Consensus {consensus.value.lower()} from {', '.join(supporting)}."]
    if contradicting:
        parts.append(f"Contradicting strategies: {', '.join(contradicting)}.")
    parts.append(regime.explanation)
    parts.append(htf_note)
    if regime.volatility.value in ("HIGH", "LOW"):
        parts.append(f"Volatility regime is {regime.volatility.value.lower()}.")
    return StrategyEvaluation(
        symbol=symbol, timeframe=timeframe, as_of=as_of, regime=regime, results=results,
        consensus=consensus, supporting=supporting, contradicting=contradicting,
        evidence_quality=evidence_quality, quality_score=quality_score, data_fresh=data_fresh,
        higher_timeframe_direction=htf_direction, higher_timeframe_weight=htf_weight,
        explanation=" ".join(parts),
    )


def _empty_evaluation(symbol: str, timeframe: Timeframe, as_of: datetime, reason: str,
                      stream: Sequence[Candle]) -> StrategyEvaluation:
    from ..regime import Regime, VolatilityRegime
    regime = RegimeAssessment(Regime.UNDEFINED, VolatilityRegime.UNKNOWN, None, None, None, None, reason)
    results = tuple(
        StrategyResult(
            strategy=module.NAME, category=module.CATEGORY, direction=Direction.NEUTRAL,
            pattern=Pattern.NONE,
            applicable=False, confidence=0.0, freshness="UNKNOWN", entry_zones=(), stop_level=None,
            entry_conditions="No entry condition met.", invalidation="No active setup.",
            supporting=(), contradicting=(), explanation=reason,
        )
        for module in STRATEGY_MODULES
    )
    return StrategyEvaluation(
        symbol=symbol, timeframe=timeframe, as_of=as_of, regime=regime, results=results,
        consensus=Direction.NEUTRAL, supporting=(), contradicting=(), evidence_quality="NONE",
        quality_score=0.0, data_fresh=False, higher_timeframe_direction=Direction.UNKNOWN,
        higher_timeframe_weight=0.0, explanation=reason,
    )
