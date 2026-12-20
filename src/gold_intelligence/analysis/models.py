"""Typed outputs shared by technical analysis components."""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class IndicatorSeries:
    """An indicator aligned one-to-one with input candles; warm-up entries are None."""

    name: str
    period: int
    values: tuple[float | None, ...]

    def __post_init__(self) -> None:
        if not self.name:
            raise ValueError("indicator name is required")
        if self.period < 1:
            raise ValueError("indicator period must be positive")
