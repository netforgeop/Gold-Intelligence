"""Typed multi-timeframe analysis reports and evidence traceability."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import Enum

from gold_intelligence.market_data.models import Timeframe
from .indicators import IndicatorSeries
from .levels import LevelAnalysis
from .structure import StructureAnalysis
from .zones import ZoneAnalysis


class Availability(str, Enum):
    READY = "READY"
    PARTIAL = "PARTIAL"
    INSUFFICIENT = "INSUFFICIENT"
    MISSING = "MISSING"
    INVALID = "INVALID"


class Freshness(str, Enum):
    FRESH = "FRESH"
    STALE = "STALE"
    UNKNOWN = "UNKNOWN"


class Direction(str, Enum):
    BULLISH = "BULLISH"
    BEARISH = "BEARISH"
    NEUTRAL = "NEUTRAL"
    CONFLICTED = "CONFLICTED"
    UNKNOWN = "UNKNOWN"


class Momentum(str, Enum):
    POSITIVE = "POSITIVE"
    NEGATIVE = "NEGATIVE"
    NEUTRAL = "NEUTRAL"
    UNAVAILABLE = "UNAVAILABLE"


class SummaryState(str, Enum):
    BULLISH = "BULLISH"
    BEARISH = "BEARISH"
    NEUTRAL = "NEUTRAL"
    MIXED = "MIXED"
    INSUFFICIENT = "INSUFFICIENT"


@dataclass(frozen=True, slots=True)
class TimeframeAnalysis:
    timeframe: Timeframe
    availability: Availability
    freshness: Freshness
    symbol: str
    provider: str | None
    as_of: datetime
    candle_count: int
    first_candle_timestamp: datetime | None
    latest_candle_timestamp: datetime | None
    first_closed_at: datetime | None
    latest_closed_at: datetime | None
    latest_close: float | None
    data_age_seconds: float | None
    ema_alignment: Direction
    trend: Direction
    momentum: Momentum
    ema_values: tuple[tuple[str, float | None], ...]
    rsi: float | None
    atr: float | None
    structure: StructureAnalysis | None
    levels: LevelAnalysis | None
    zones: ZoneAnalysis | None
    warnings: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class EvidenceItem:
    evidence_id: str
    timeframe: Timeframe
    component: str
    direction: Direction
    candle_timestamp: datetime
    available_at: datetime
    description: str
    reference_value: float | None
    eligible_for_confluence: bool
    exclusion_reason: str | None = None


@dataclass(frozen=True, slots=True)
class EvidenceConflict:
    bullish_evidence_id: str
    bearish_evidence_id: str
    reason: str


@dataclass(frozen=True, slots=True)
class MultiTimeframeSummary:
    state: SummaryState
    direction: Direction
    confluence_score: float | None
    bullish_weight: float
    bearish_weight: float
    neutral_timeframes: tuple[Timeframe, ...]
    stale_timeframes: tuple[Timeframe, ...]
    missing_timeframes: tuple[Timeframe, ...]
    conflicts: tuple[EvidenceConflict, ...]
    source_conflict: bool
    explanation: str


@dataclass(frozen=True, slots=True)
class MultiTimeframeReport:
    symbol: str
    as_of: datetime
    expected_timeframes: tuple[Timeframe, ...]
    timeframes: tuple[TimeframeAnalysis, ...]
    evidence: tuple[EvidenceItem, ...]
    summary: MultiTimeframeSummary
    warnings: tuple[str, ...]

    def for_timeframe(self, timeframe: Timeframe) -> TimeframeAnalysis:
        """Return the requested timeframe entry, including an explicit missing record."""
        return next(item for item in self.timeframes if item.timeframe is timeframe)
