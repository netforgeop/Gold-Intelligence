"""Optional OpenAI-compatible cloud narrative adapter; technical decisions stay deterministic."""
from __future__ import annotations

from dataclasses import dataclass
import json
import os
import threading
import time
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


@dataclass(frozen=True, slots=True)
class AdvisorResult:
    available: bool
    summary: str | None
    caveats: tuple[str, ...]
    error: str | None = None


class CloudAdvisor:
    """Provider-independent JSON chat adapter with no secret persistence."""

    def __init__(self, *, api_key: str | None = None, endpoint: str | None = None,
                 model: str | None = None, timeout_seconds: float = 8.0,
                 minimum_interval_seconds: float = 1.0) -> None:
        self.api_key = api_key if api_key is not None else os.getenv("GOLD_AI_API_KEY", "")
        self.endpoint = endpoint if endpoint is not None else os.getenv("GOLD_AI_ENDPOINT", "")
        self.model = model if model is not None else os.getenv("GOLD_AI_MODEL", "")
        if timeout_seconds <= 0 or minimum_interval_seconds < 0:
            raise ValueError("timeouts must be positive and rate interval non-negative")
        self.timeout_seconds = timeout_seconds
        self.minimum_interval_seconds = minimum_interval_seconds
        self._lock = threading.Lock()
        self._last_request = 0.0

    def explain(self, *, technical_snapshot: dict[str, Any]) -> AdvisorResult:
        if not (self.api_key and self.endpoint and self.model):
            return AdvisorResult(False, None, (), "AI service is not configured.")
        if len(json.dumps(technical_snapshot, separators=(",", ":"))) > 50_000:
            return AdvisorResult(False, None, (), "Technical snapshot exceeds the 50 KB input limit.")
        with self._lock:
            delay = self.minimum_interval_seconds - (time.monotonic() - self._last_request)
            if delay > 0:
                time.sleep(delay)
            self._last_request = time.monotonic()
        payload = {
            "model": self.model,
            "temperature": 0,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": "Explain only the supplied deterministic technical evidence. Do not predict prices, provide trading advice, invent facts, or claim certainty. Write the summary and every caveat in Persian (Farsi) using Persian script; keep numbers as digits. Return JSON with exactly a string summary and an array of string caveats."},
                {"role": "user", "content": json.dumps(technical_snapshot, separators=(",", ":"))},
            ],
        }
        request = Request(self.endpoint, data=json.dumps(payload).encode(), method="POST",
                          headers={"Content-Type": "application/json", "User-Agent": "GoldIntelligence/1.0",
                                   "Authorization": f"Bearer {self.api_key}"})
        try:
            with urlopen(request, timeout=self.timeout_seconds) as response:
                if response.status < 200 or response.status >= 300:
                    return AdvisorResult(False, None, (), f"AI provider returned HTTP {response.status}.")
                raw = response.read(64_001)
            if len(raw) > 64_000:
                raise ValueError("response exceeds 64 KB")
            envelope = json.loads(raw)
            content = envelope["choices"][0]["message"]["content"]
            if not isinstance(content, str) or len(content) > 8_000:
                raise ValueError("invalid or oversized assistant content")
            parsed = json.loads(content)
            if set(parsed) != {"summary", "caveats"} or not isinstance(parsed["summary"], str) or not isinstance(parsed["caveats"], list) or not all(isinstance(item, str) for item in parsed["caveats"]):
                raise ValueError("response does not match the required JSON schema")
            if not parsed["summary"].strip() or len(parsed["caveats"]) > 20 or any(len(item) > 1000 for item in parsed["caveats"]):
                raise ValueError("response values exceed validation bounds")
            return AdvisorResult(True, parsed["summary"], tuple(parsed["caveats"]))
        except (HTTPError, URLError, TimeoutError, OSError, ValueError, KeyError, IndexError, TypeError) as exc:
            return AdvisorResult(False, None, (), f"AI enrichment unavailable: {type(exc).__name__}.")
