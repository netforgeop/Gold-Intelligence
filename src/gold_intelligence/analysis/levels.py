"""Confirmed support/resistance levels from repeated swing reactions."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import math
from typing import Sequence

from gold_intelligence.market_data.models import Candle, Timeframe

from .indicators import calculate_atr
from .structure import SwingKind, analyze_structure


@dataclass(frozen=True, slots=True)
class LevelConfig:
    price_tolerance: float = 1.0
    min_touches: int = 2
    reaction_bars: int = 3
    atr_period: int = 14
    min_reaction_atr: float = 0.5
    touch_strength_scale: float = 4.0
    reaction_strength_scale: float = 2.0
    touch_weight: float = 0.6
    left_bars: int = 2
    right_bars: int = 2

    def __post_init__(self) -> None:
        if not math.isfinite(self.price_tolerance) or self.price_tolerance < 0:
            raise ValueError("price_tolerance must be finite and non-negative")
        if self.min_touches < 1 or self.reaction_bars < 1 or self.atr_period < 1:
            raise ValueError("touch count, reaction bars, and ATR period must be positive")
        if self.left_bars < 1 or self.right_bars < 1:
            raise ValueError("swing confirmation widths must be positive")
        if not math.isfinite(self.min_reaction_atr) or self.min_reaction_atr <= 0:
            raise ValueError("min_reaction_atr must be finite and positive")
        if (not math.isfinite(self.touch_strength_scale) or not math.isfinite(self.reaction_strength_scale)
                or self.touch_strength_scale <= 0 or self.reaction_strength_scale <= 0):
            raise ValueError("strength scales must be finite and positive")
        if not 0.0 <= self.touch_weight <= 1.0:
            raise ValueError("touch_weight must be between zero and one")


@dataclass(frozen=True, slots=True)
class LevelTouch:
    pivot_timestamp: datetime
    pivot_confirmed_at: datetime
    reaction_confirmed_at: datetime
    price: float
    reaction_atr: float


@dataclass(frozen=True, slots=True)
class PriceLevel:
    symbol: str
    timeframe: Timeframe
    provider: str
    kind: str  # SUPPORT or RESISTANCE
    price: float
    touch_count: int
    strength_score: float
    creation_timestamp: datetime
    last_confirmation_timestamp: datetime
    touches: tuple[LevelTouch, ...]
    explanation: str


@dataclass(frozen=True, slots=True)
class LevelAnalysis:
    symbol: str
    timeframe: Timeframe | None
    provider: str
    analysis_timestamp: datetime
    supports: tuple[PriceLevel, ...]
    resistances: tuple[PriceLevel, ...]
    warnings: tuple[str, ...]


def detect_support_resistance(
    candles: Sequence[Candle],
    *,
    as_of: datetime,
    config: LevelConfig = LevelConfig(),
) -> LevelAnalysis:
    """Find clusters of confirmed swing reactions observable by ``as_of``.

    Touch reactions are qualified only after a complete ``reaction_bars``
    forward window has closed. The favorable excursion is divided by ATR at the
    pivot; no partial window is used to score a level.
    """
    _validate(candles)
    cutoff = _utc(as_of)
    if candles:
        symbol, timeframe, provider = candles[0].symbol, candles[0].timeframe, candles[0].provider
    else:
        symbol, timeframe, provider = "", None, ""
    indexed = [(i, c) for i, c in enumerate(candles) if _close_time(c) <= cutoff]
    closed = [c for _, c in indexed]
    warnings: list[str] = []
    if not closed:
        return LevelAnalysis(symbol, timeframe, provider, cutoff, (), (), ("No closed candles are available.",))

    structure = analyze_structure(
        candles, as_of=cutoff, left_bars=config.left_bars, right_bars=config.right_bars,
    )
    atr = calculate_atr(closed, config.atr_period).values
    local_by_original = {original: i for i, (original, _) in enumerate(indexed)}
    candidates: dict[str, list[LevelTouch]] = {"SUPPORT": [], "RESISTANCE": []}
    skipped_atr = 0
    skipped_window = 0
    for swing in structure.confirmed_swings:
        local = local_by_original[swing.candle_index]
        if local + config.reaction_bars >= len(closed):
            skipped_window += 1
            continue
        base_atr = atr[local]
        if base_atr is None or base_atr <= 0:
            skipped_atr += 1
            continue
        later = closed[local + 1:local + 1 + config.reaction_bars]
        if swing.kind is SwingKind.LOW:
            excursion = max(c.high for c in later) - swing.price
            kind = "SUPPORT"
        else:
            excursion = swing.price - min(c.low for c in later)
            kind = "RESISTANCE"
        reaction = max(0.0, excursion / base_atr)
        if reaction < config.min_reaction_atr:
            continue
        reaction_end = local + config.reaction_bars
        reaction_end_time = _close_time(closed[reaction_end])
        available_at = max(swing.confirmed_at or _close_time(closed[local]), reaction_end_time)
        candidates[kind].append(LevelTouch(
            swing.candle_timestamp, swing.confirmed_at or _close_time(closed[local]),
            available_at, swing.price, reaction,
        ))

    if skipped_atr:
        warnings.append(f"{skipped_atr} confirmed swing reaction(s) lacked warmed-up ATR and were omitted.")
    if skipped_window:
        warnings.append(f"{skipped_window} recent swing(s) lacked a complete reaction window and were omitted.")
    supports = _cluster_levels(candidates["SUPPORT"], "SUPPORT", symbol, timeframe, provider, config)
    resistances = _cluster_levels(candidates["RESISTANCE"], "RESISTANCE", symbol, timeframe, provider, config)
    if not supports and not resistances:
        warnings.append("No levels met the confirmed-touch, reaction, and minimum-touch requirements.")
    return LevelAnalysis(symbol, timeframe, provider, cutoff, tuple(supports), tuple(resistances), tuple(warnings))


def _cluster_levels(
    touches: list[LevelTouch], kind: str, symbol: str, timeframe: Timeframe,
    provider: str, config: LevelConfig,
) -> list[PriceLevel]:
    groups: list[list[LevelTouch]] = []
    for touch in sorted(touches, key=lambda t: (t.reaction_confirmed_at, t.pivot_timestamp)):
        if not groups:
            groups.append([touch])
            continue
        # Assign to the nearest admissible cluster. A bounded total span prevents
        # a chain of nearby prices from merging into one distant level.
        choices: list[tuple[float, int]] = []
        for group_index, group in enumerate(groups):
            prices = [t.price for t in group]
            center = sum(prices) / len(prices)
            combined = prices + [touch.price]
            span_ok = max(combined) - min(combined) <= 2.0 * config.price_tolerance
            if span_ok and abs(touch.price - center) <= config.price_tolerance:
                choices.append((abs(touch.price - center), group_index))
        if choices:
            groups[min(choices)[1]].append(touch)
        else:
            groups.append([touch])

    levels: list[PriceLevel] = []
    for group in groups:
        if len(group) < config.min_touches:
            continue
        group = sorted(group, key=lambda t: (t.reaction_confirmed_at, t.pivot_timestamp))
        price = sum(t.price for t in group) / len(group)
        mean_reaction = sum(t.reaction_atr for t in group) / len(group)
        touch_score = min(len(group) / config.touch_strength_scale, 1.0)
        reaction_score = min(mean_reaction / config.reaction_strength_scale, 1.0)
        strength = 100.0 * (config.touch_weight * touch_score + (1.0 - config.touch_weight) * reaction_score)
        levels.append(PriceLevel(
            symbol, timeframe, provider, kind, price, len(group), round(strength, 2),
            group[0].reaction_confirmed_at, group[-1].reaction_confirmed_at, tuple(group),
            f"{len(group)} confirmed {kind.lower()} swing reactions clustered within "
            f"{config.price_tolerance:g} price units; mean favorable reaction "
            f"{mean_reaction:.2f} ATR; strength combines touch count and reaction quality.",
        ))
    return sorted(levels, key=lambda level: level.price)


def _validate(candles: Sequence[Candle]) -> None:
    previous: Candle | None = None
    for candle in candles:
        if not isinstance(candle, Candle):
            raise TypeError("level detection requires normalized Candle values")
        if previous is not None:
            if (candle.symbol, candle.timeframe, candle.provider) != (previous.symbol, previous.timeframe, previous.provider):
                raise ValueError("level input must have one symbol, timeframe, and provider")
            if candle.timestamp <= previous.timestamp:
                raise ValueError("candles must be strictly chronological without duplicate timestamps")
        previous = candle


def _utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        raise ValueError("as_of must be timezone-aware")
    return value.astimezone(timezone.utc)


def _close_time(candle: Candle) -> datetime:
    return candle.timestamp + timedelta(seconds=candle.timeframe.seconds)
