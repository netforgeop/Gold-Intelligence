"""Candle data integrity checks. Reporting only; no candles are filled or altered."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import math

from gold_intelligence.market_data.models import Candle, Timeframe


@dataclass(frozen=True, slots=True)
class CandleGap:
    previous_timestamp: datetime
    next_timestamp: datetime
    missing_seconds: float
    missing_bars: int


@dataclass(frozen=True, slots=True)
class DataQualityReport:
    symbol: str
    timeframe: Timeframe
    provider: str | None
    as_of: datetime
    total_candles: int
    closed_candles: int
    incomplete_candles: int
    future_candles: int
    duplicate_count: int
    out_of_order_count: int
    gap_count: int
    gaps: tuple[CandleGap, ...]
    largest_gap_seconds: float | None
    mixed_identity_count: int
    invalid_ohlc_count: int
    warnings: tuple[str, ...]
    ok: bool


def inspect_candle_data(
    candles: list[Candle] | tuple[Candle, ...], *,
    symbol: str,
    timeframe: Timeframe,
    as_of: datetime,
    provider: str | None = None,
) -> DataQualityReport:
    """Inspect timestamps, duplicates, gaps, incomplete/future bars and identity.

    A candle is closed only when ``timestamp + timeframe duration <= as_of``.
    Gaps are reported and never filled; weekend/session breaks can create large
    gaps. ``ok`` is false only for structural/identity/OHLC defects, which are
    stronger than an expected calendar gap.
    """
    if as_of.tzinfo is None:
        raise ValueError("as_of must be timezone-aware")
    cutoff = as_of.astimezone(timezone.utc)
    step = timedelta(seconds=timeframe.seconds)
    warnings: list[str] = []
    seen: set[datetime] = set()
    previous: Candle | None = None
    closed = incomplete = future = duplicates = out_of_order = mixed = invalid_ohlc = 0
    gaps: list[CandleGap] = []
    providers: set[str] = set()
    symbols: set[str] = set()
    timeframes: set[Timeframe] = set()
    for candle in candles:
        if not isinstance(candle, Candle):
            raise TypeError("inspect_candle_data requires normalized Candle inputs")
        providers.add(candle.provider)
        symbols.add(candle.symbol)
        timeframes.add(candle.timeframe)
        if candle.symbol != symbol or candle.timeframe is not timeframe or (
            provider is not None and candle.provider != provider
        ):
            mixed += 1
        values = (candle.open, candle.high, candle.low, candle.close)
        if (not all(math.isfinite(value) for value in values)
                or candle.high < max(candle.open, candle.close, candle.low)
                or candle.low > min(candle.open, candle.close, candle.high)
                or candle.tick_volume < 0):
            invalid_ohlc += 1
        close_time = candle.timestamp + step
        if close_time <= cutoff:
            closed += 1
        elif candle.timestamp <= cutoff:
            incomplete += 1
        else:
            future += 1
        if candle.timestamp in seen:
            duplicates += 1
        seen.add(candle.timestamp)
        if previous is not None:
            if candle.timestamp < previous.timestamp:
                out_of_order += 1
            elif candle.timestamp == previous.timestamp:
                pass  # already counted as a duplicate
            else:
                delta = candle.timestamp - previous.timestamp
                if delta > step and candle.timeframe is timeframe and previous.timeframe is timeframe:
                    missing_seconds = (delta - step).total_seconds()
                    gaps.append(CandleGap(
                        previous.timestamp, candle.timestamp, missing_seconds,
                        max(1, int(round(missing_seconds / timeframe.seconds))),
                    ))
        if previous is None or candle.timestamp > previous.timestamp:
            previous = candle
    if len(symbols) > 1 or symbol not in symbols and symbols:
        warnings.append("Mixed or unexpected symbol values detected: " + ", ".join(sorted(symbols)) + ".")
    if len(timeframes) > 1 or (timeframes and timeframe not in timeframes):
        warnings.append("Mixed or unexpected timeframe values detected: " + ", ".join(tf.value for tf in sorted(timeframes, key=lambda item: item.value)) + ".")
    if len(providers) > 1 or (provider is not None and providers - {provider}):
        warnings.append("Mixed or unexpected provider identities detected.")
    if duplicates:
        warnings.append(f"{duplicates} duplicate timestamp(s) detected.")
    if out_of_order:
        warnings.append(f"{out_of_order} out-of-order timestamp(s) detected.")
    if invalid_ohlc:
        warnings.append(f"{invalid_ohlc} candle(s) failed OHLC/volume integrity checks.")
    if incomplete:
        warnings.append(f"{incomplete} candle(s) are started but not closed at as_of and are excluded from calculations.")
    if future:
        warnings.append(f"{future} candle(s) start after as_of and are excluded from calculations.")
    if gaps:
        largest = max(gap.missing_seconds for gap in gaps)
        warnings.append(
            f"{len(gaps)} timestamp gap(s) detected; largest missing span {largest:.0f} seconds. "
            "Gaps are reported, not filled; market session/weekend breaks can be normal."
        )
    else:
        largest = None
    ok = not (duplicates or out_of_order or mixed or invalid_ohlc)
    return DataQualityReport(
        symbol, timeframe, provider, cutoff, len(candles), closed, incomplete, future,
        duplicates, out_of_order, len(gaps), tuple(gaps), largest, mixed, invalid_ohlc,
        tuple(warnings), ok,
    )
