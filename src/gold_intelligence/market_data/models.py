"""Validated, provider-attributed market data value objects."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from enum import Enum
import math


class MarketState(str, Enum):
    LIVE = "LIVE"
    DELAYED = "DELAYED"
    HISTORICAL = "HISTORICAL"
    DISCONNECTED = "DISCONNECTED"


class Timeframe(str, Enum):
    M1 = "M1"
    M5 = "M5"
    M15 = "M15"
    M30 = "M30"
    H1 = "H1"
    H4 = "H4"
    D1 = "D1"

    @property
    def seconds(self) -> int:
        return {"M1": 60, "M5": 300, "M15": 900, "M30": 1800,
                "H1": 3600, "H4": 14400, "D1": 86400}[self.value]


def _valid_price(value: float) -> bool:
    return math.isfinite(value) and value > 0


def _aware_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        raise ValueError("timestamp must be timezone-aware")
    return value.astimezone(timezone.utc)


@dataclass(frozen=True, slots=True)
class Tick:
    symbol: str
    bid: float
    ask: float
    source_timestamp: datetime
    received_at: datetime
    provider: str = "MetaTrader5"

    def __post_init__(self) -> None:
        if not self.symbol.strip() or not self.provider.strip():
            raise ValueError("symbol and provider are required")
        if not _valid_price(self.bid) or not _valid_price(self.ask) or self.ask < self.bid:
            raise ValueError("tick prices must be finite, positive, and ask >= bid")
        object.__setattr__(self, "source_timestamp", _aware_utc(self.source_timestamp))
        object.__setattr__(self, "received_at", _aware_utc(self.received_at))


@dataclass(frozen=True, slots=True)
class Candle:
    symbol: str
    timeframe: Timeframe
    timestamp: datetime
    open: float
    high: float
    low: float
    close: float
    tick_volume: int
    provider: str = "MetaTrader5"
    state: MarketState = MarketState.HISTORICAL

    def __post_init__(self) -> None:
        if not self.symbol.strip() or not self.provider.strip():
            raise ValueError("symbol and provider are required")
        object.__setattr__(self, "timestamp", _aware_utc(self.timestamp))
        values = (self.open, self.high, self.low, self.close)
        if not all(_valid_price(v) for v in values):
            raise ValueError("OHLC values must be finite and positive")
        if self.high < max(self.open, self.close, self.low) or self.low > min(self.open, self.close, self.high):
            raise ValueError("invalid OHLC range")
        if self.tick_volume < 0:
            raise ValueError("tick_volume cannot be negative")
        if self.state not in (MarketState.HISTORICAL, MarketState.LIVE, MarketState.DELAYED):
            raise ValueError("candle cannot have DISCONNECTED state")
