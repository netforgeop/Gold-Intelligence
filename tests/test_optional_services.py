import io
import json
from datetime import date, datetime, timezone

from gold_intelligence.config import load_env_file
from gold_intelligence.services.ai_advisor import CloudAdvisor
from gold_intelligence.services.news_calendar import FinnhubCalendar


class FakeResponse(io.BytesIO):
    status = 200

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()


def test_ai_missing_config_fails_gracefully():
    result = CloudAdvisor(api_key="", endpoint="", model="").explain(technical_snapshot={})
    assert not result.available
    assert result.summary is None
    assert "not configured" in result.error


def test_ai_validates_provider_json(monkeypatch):
    content = json.dumps({
        "action": "sell", "summary": "Evidence is mixed.", "entry": "3650", "stop_loss": "3660",
        "take_profit": "3620", "target": "تا حدود 3620 پایین می‌رود", "news": "خبر مهمی نیست.",
        "caveats": ["Not predictive."],
    })
    response = FakeResponse(json.dumps({"choices": [{"message": {"content": content}}]}).encode())
    monkeypatch.setattr("gold_intelligence.services.ai_advisor.urlopen", lambda *args, **kwargs: response)
    advisor = CloudAdvisor(api_key="test", endpoint="https://example.invalid/chat", model="m", minimum_interval_seconds=0)
    result = advisor.explain(technical_snapshot={"state": "MIXED"})
    assert result.available
    assert result.summary == "Evidence is mixed."
    assert result.caveats == ("Not predictive.",)
    assert result.action == "SELL"
    assert result.entry == "3650" and result.stop_loss == "3660" and result.take_profit == "3620"
    assert result.target == "تا حدود 3620 پایین می‌رود" and result.news == "خبر مهمی نیست."


def test_ai_rejects_malformed_structured_response(monkeypatch):
    response = FakeResponse(json.dumps({"choices": [{"message": {"content": "{bad"}}]}).encode())
    monkeypatch.setattr("gold_intelligence.services.ai_advisor.urlopen", lambda *args, **kwargs: response)
    result = CloudAdvisor(api_key="test", endpoint="https://example.invalid/chat", model="m", minimum_interval_seconds=0).explain(technical_snapshot={})
    assert not result.available
    assert "unavailable" in result.error


def test_ai_ignores_unknown_action_and_coerces_numbers(monkeypatch):
    content = json.dumps({"action": "HOLD", "summary": "x", "entry": 3650, "caveats": "one note"})
    response = FakeResponse(json.dumps({"choices": [{"message": {"content": content}}]}).encode())
    monkeypatch.setattr("gold_intelligence.services.ai_advisor.urlopen", lambda *args, **kwargs: response)
    result = CloudAdvisor(api_key="test", endpoint="https://example.invalid/chat", model="m", minimum_interval_seconds=0).explain(technical_snapshot={})
    assert result.available and result.action is None
    assert result.entry == "3650" and result.caveats == ("one note",)


def test_news_missing_key_is_explicit():
    result = FinnhubCalendar(api_key="").fetch(date(2025, 1, 1), date(2025, 1, 2))
    assert not result.available and result.stale and not result.events


def test_news_events_are_utc_and_provenanced(monkeypatch):
    payload = {"economicCalendar": [{"time": "2025-01-01T12:00:00Z", "event": "CPI", "currency": "USD",
                                    "impact": "high", "actual": "3.0", "estimate": "2.9", "prev": "2.8"}]}
    response = FakeResponse(json.dumps(payload).encode())
    monkeypatch.setattr("gold_intelligence.services.news_calendar.urlopen", lambda *args, **kwargs: response)
    now = datetime(2025, 1, 1, 12, 1, tzinfo=timezone.utc)
    result = FinnhubCalendar(api_key="test").fetch(date(2025, 1, 1), date(2025, 1, 2), now=now)
    assert result.available and not result.stale
    event = result.events[0]
    assert event.event_time_utc == now.replace(minute=0)
    assert event.actual == "3.0" and event.forecast == "2.9" and event.previous == "2.8"
    assert event.source == "Finnhub economic calendar" and event.retrieved_at_utc == now


def test_env_loader_reads_local_file_without_overwriting_existing_env(tmp_path, monkeypatch):
    env_file = tmp_path / ".env"
    env_file.write_text(
        "[TEMPLATE]\n# comment\nGOLD_AI_API_KEY=from-file\n"
        "export GOLD_AI_MODEL=\"model-x\"\nFINNHUB_API_KEY='secret-y'\n"
        "GOLD_INTELLIGENCE_DB_PATH=keep-existing\n",
        encoding="utf-8",
    )
    for name in ("GOLD_AI_API_KEY", "GOLD_AI_MODEL", "FINNHUB_API_KEY", "GOLD_INTELLIGENCE_DB_PATH"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("GOLD_INTELLIGENCE_DB_PATH", "already-set")
    loaded = load_env_file(env_file)
    assert loaded == env_file
    assert __import__("os").environ["GOLD_AI_API_KEY"] == "from-file"
    assert __import__("os").environ["GOLD_AI_MODEL"] == "model-x"
    assert __import__("os").environ["FINNHUB_API_KEY"] == "secret-y"
    assert __import__("os").environ["GOLD_INTELLIGENCE_DB_PATH"] == "already-set"
    assert load_env_file(tmp_path / "missing.env") is None
