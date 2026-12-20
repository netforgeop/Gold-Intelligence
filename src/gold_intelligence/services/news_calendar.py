"""Finnhub economic-calendar adapter with explicit unavailable/stale states."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
import os
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen
import json


@dataclass(frozen=True, slots=True)
class EconomicEvent:
    event: str
    currency: str
    impact: str
    event_time_utc: datetime
    actual: str | None
    forecast: str | None
    previous: str | None
    source: str
    retrieved_at_utc: datetime


@dataclass(frozen=True, slots=True)
class CalendarResult:
    available: bool
    events: tuple[EconomicEvent, ...]
    retrieved_at_utc: datetime | None
    stale: bool
    error: str | None = None


class FinnhubCalendar:
    """Uses Finnhub's documented economic calendar endpoint; never scrapes pages."""

    endpoint = "https://finnhub.io/api/v1/calendar/economic"

    def __init__(self, *, api_key: str | None = None, timeout_seconds: float = 8.0,
                 max_age: timedelta = timedelta(hours=2)) -> None:
        self.api_key = api_key if api_key is not None else os.getenv("FINNHUB_API_KEY", "")
        if timeout_seconds <= 0 or max_age.total_seconds() <= 0:
            raise ValueError("timeout and max_age must be positive")
        self.timeout_seconds = timeout_seconds
        self.max_age = max_age

    def fetch(self, start: date, end: date, *, now: datetime | None = None) -> CalendarResult:
        retrieved = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
        if not self.api_key:
            return CalendarResult(False, (), None, True, "News calendar is not configured.")
        if end < start or (end - start).days > 31:
            return CalendarResult(False, (), None, True, "Calendar range must be ordered and no longer than 32 days.")
        query = urlencode({"from": start.isoformat(), "to": end.isoformat(), "token": self.api_key})
        request = Request(f"{self.endpoint}?{query}", headers={"Accept": "application/json"})
        try:
            with urlopen(request, timeout=self.timeout_seconds) as response:
                raw = response.read(1_000_001)
            if len(raw) > 1_000_000:
                raise ValueError("calendar response exceeds 1 MB")
            payload = json.loads(raw)
            rows = payload.get("economicCalendar")
            if not isinstance(rows, list):
                raise ValueError("calendar response is missing economicCalendar list")
            events = []
            for row in rows:
                if not isinstance(row, dict) or not isinstance(row.get("time"), str) or not isinstance(row.get("event"), str):
                    continue
                timestamp = datetime.fromisoformat(row["time"].replace("Z", "+00:00"))
                if timestamp.tzinfo is None:
                    continue
                event_time = timestamp.astimezone(timezone.utc)
                if event_time.date() < start or event_time.date() > end:
                    continue
                events.append(EconomicEvent(
                    event=row["event"], currency=str(row.get("currency") or ""),
                    impact=str(row.get("impact") or "Unknown"), event_time_utc=event_time,
                    actual=_optional_string(row.get("actual")),
                    forecast=_optional_string(row.get("estimate")),
                    previous=_optional_string(row.get("prev")),
                    source="Finnhub economic calendar", retrieved_at_utc=retrieved,
                ))
            events.sort(key=lambda item: item.event_time_utc)
            return CalendarResult(True, tuple(events), retrieved, False)
        except (HTTPError, URLError, TimeoutError, OSError, ValueError, TypeError) as exc:
            return CalendarResult(False, (), retrieved, True, f"News calendar unavailable: {type(exc).__name__}.")


def _optional_string(value: object) -> str | None:
    return None if value is None else str(value)
