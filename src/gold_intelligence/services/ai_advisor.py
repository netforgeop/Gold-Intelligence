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

ACTIONS = ("BUY", "SELL", "WAIT")
TEXT_FIELDS = ("entry", "stop_loss", "take_profit", "target", "news", "analysis", "alternatives")
SYSTEM_PROMPT = (
    "You are a careful, evidence-based gold (XAUUSD) trading analyst writing for a non-expert. "
    "Use ONLY the deterministic strategy results, validated trade_setup and events in the input; never "
    "invent or change a price, level, number or news event. Set action exactly to trade_setup.action and "
    "explain why the setup is valid or invalid, including disagreements between strategies, market "
    "structure, confirmed versus developing evidence, and why WAIT is correct when there is no valid setup. "
    "Never describe a PENDING setup as an immediate opportunity. Write all text only in Persian script "
    "with digits and no English words. Return JSON only with keys: action, summary, entry, stop_loss, "
    "take_profit, target, news, caveats, analysis, alternatives. When action is WAIT, leave entry, "
    "stop_loss and take_profit as empty strings."
)


@dataclass(frozen=True, slots=True)
class AdvisorResult:
    available: bool
    summary: str | None
    caveats: tuple[str, ...]
    error: str | None = None
    action: str | None = None
    entry: str = ""
    stop_loss: str = ""
    take_profit: str = ""
    target: str = ""
    news: str = ""
    analysis: str = ""
    alternatives: str = ""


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
            "max_tokens": 2500,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": SYSTEM_PROMPT},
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
            return _parse_advisor_content(content)
        except (HTTPError, URLError, TimeoutError, OSError, ValueError, KeyError, IndexError, TypeError) as exc:
            return AdvisorResult(False, None, (), f"AI enrichment unavailable: {type(exc).__name__}.")


def _parse_advisor_content(content: str) -> AdvisorResult:
    parsed = json.loads(content)
    if not isinstance(parsed, dict):
        raise ValueError("response is not a JSON object")
    summary = parsed.get("summary")
    if not isinstance(summary, str):
        raise ValueError("response does not match the required JSON schema")
    summary = summary.strip()
    if not summary or len(summary) > 2_000:
        raise ValueError("response values exceed validation bounds")
    raw_caveats = parsed.get("caveats", [])
    if isinstance(raw_caveats, str):
        raw_caveats = [raw_caveats]
    if not isinstance(raw_caveats, list):
        raise ValueError("response caveats are invalid")
    caveats = tuple(
        str(item).strip() for item in raw_caveats
        if isinstance(item, (str, int, float)) and str(item).strip()
    )
    if len(caveats) > 20 or any(len(item) > 1_000 for item in caveats):
        raise ValueError("response values exceed validation bounds")
    action = parsed.get("action")
    action_key = None
    if isinstance(action, str) and action.strip():
        token = action.strip().upper().split()[0]
        if token in ACTIONS:
            action_key = token
    fields: dict[str, str] = {}
    for key in TEXT_FIELDS:
        value = parsed.get(key, "")
        if value is None:
            value = ""
        elif isinstance(value, (int, float)):
            value = str(value)
        elif not isinstance(value, str):
            value = ""
        value = value.strip()
        if len(value) > 400:
            raise ValueError(f"response field {key} is invalid")
        fields[key] = value
    return AdvisorResult(True, summary, caveats, None, action_key, **fields)
