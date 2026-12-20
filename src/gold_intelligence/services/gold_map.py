"""Parse user-supplied support/resistance 'treasure map' text for chart drawing."""
from __future__ import annotations

from dataclasses import dataclass
import math
import re

MAX_ZONES = 500
_DIGITS = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩٫", "01234567890123456789.")
_LINE_PATTERN = re.compile(
    r"^\s*(?P<a>\d+(?:\.\d+)?)\s*[-–—−]\s*(?P<b>\d+(?:\.\d+)?)\s*"
    r"(?P<marks>[\U0001F535\U0001F534\ufe0f\s]*)$"
)


@dataclass(frozen=True, slots=True)
class GoldZone:
    low: float
    high: float
    support: bool
    resistance: bool


def parse_gold_map(text: str) -> list[GoldZone]:
    """Extract price ranges from text like '3940 - 3938 🔵🔴'.

    Lines without a strict 'price - price' range are ignored, so titles and
    dates are never treated as levels. Blue circle marks support and red
    circle marks resistance. Output is sorted from the highest zone down.
    """
    zones: list[GoldZone] = []
    seen: set[tuple[float, float, bool, bool]] = set()
    for raw_line in (text or "").splitlines():
        line = raw_line.translate(_DIGITS).strip()
        if not line:
            continue
        match = _LINE_PATTERN.match(line)
        if match is None:
            continue
        first = float(match.group("a"))
        second = float(match.group("b"))
        if not (math.isfinite(first) and math.isfinite(second)) or first <= 0 or second <= 0:
            continue
        low, high = (first, second) if first <= second else (second, first)
        low, high = round(low, 6), round(high, 6)
        marks = match.group("marks")
        zone = GoldZone(low, high, "🔵" in marks, "🔴" in marks)
        key = (zone.low, zone.high, zone.support, zone.resistance)
        if key in seen:
            continue
        seen.add(key)
        zones.append(zone)
        if len(zones) >= MAX_ZONES:
            break
    zones.sort(key=lambda zone: (-zone.high, -zone.low))
    return zones


def gold_zone_payload(zones: list[GoldZone]) -> list[dict]:
    """Convert zones to chart-friendly rows with short ASCII labels."""
    rows = []
    for zone in zones:
        if zone.support and zone.resistance:
            kind, prefix = "both", "S/R"
        elif zone.support:
            kind, prefix = "support", "S"
        elif zone.resistance:
            kind, prefix = "resistance", "R"
        else:
            kind, prefix = "neutral", "Z"
        rows.append({
            "low": zone.low,
            "high": zone.high,
            "kind": kind,
            "label": f"{prefix} {zone.low:g}-{zone.high:g}",
        })
    return rows
