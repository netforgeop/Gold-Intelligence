"""Optional cloud enrichment payloads and update records for the dashboard."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any

from gold_intelligence.market_data.models import Timeframe
from gold_intelligence.services.ai_advisor import AdvisorResult
from gold_intelligence.services.news_calendar import CalendarResult


@dataclass(frozen=True, slots=True)
class EnrichmentUpdate:
    symbol: str
    decision_timeframe: Timeframe
    calculated_at: datetime
    advisor: AdvisorResult
    calendar: CalendarResult


def _number(value: float | None, digits: int = 5) -> float | None:
    return round(value, digits) if value is not None else None


def _event_payload(event: Any) -> dict[str, Any]:
    return {
        "event": event.event,
        "currency": event.currency,
        "impact": event.impact,
        "time_utc": event.event_time_utc.isoformat(),
        "actual": event.actual,
        "forecast": event.forecast,
        "previous": event.previous,
    }


_SCENARIO_PRIORITY = {"TRIGGERED": 2, "WATCHLIST": 1, "UNAVAILABLE": 0}


def _primary_scenario(scenarios: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Pick the strongest deterministic scenario that has entry, stop and target prices."""
    usable = [item for item in scenarios
              if item["kind"] in ("BULLISH", "BEARISH") and item["entry"] and item["stop"] and item["targets"]]
    if not usable:
        return None
    return max(usable, key=lambda item: (
        _SCENARIO_PRIORITY.get(item["status"], 0),
        item["supporting_evidence"] - item["conflicting_evidence"],
        item["risk_reward"] or 0.0,
    ))


def build_technical_snapshot(snapshot: Any, *, events: Any = None) -> dict[str, Any]:
    """Build a bounded, read-only technical payload for the simple AI summary.

    The payload contains deterministic analysis fields only (never credentials,
    account data or raw candle history). It must stay below the 50 KB adapter
    input limit. AI output cannot change any deterministic signal.
    """
    report = snapshot.report
    summary = report.summary
    decision_item = next(
        (item for item in report.timeframes if item.timeframe is snapshot.decision_timeframe), None,
    )
    timeframes = []
    for item in report.timeframes:
        is_decision = item.timeframe is snapshot.decision_timeframe
        entry: dict[str, Any] = {
            "timeframe": item.timeframe.value,
            "availability": item.availability.value,
            "freshness": item.freshness.value,
            "closed_candles": item.candle_count,
            "latest_closed_at": item.latest_closed_at.isoformat() if item.latest_closed_at else None,
            "latest_close": _number(item.latest_close),
            "trend": item.trend.value,
            "ema_alignment": item.ema_alignment.value,
            "momentum": item.momentum.value,
            "ema": {name: _number(value) for name, value in item.ema_values},
            "rsi": _number(item.rsi, 3),
            "atr": _number(item.atr, 3),
        }
        structure = item.structure
        if structure is not None:
            counts = {"HH": 0, "HL": 0, "LH": 0, "LL": 0, "EQH": 0, "EQL": 0}
            for swing in structure.confirmed_swings:
                if swing.classification is not None and swing.classification.value in counts:
                    counts[swing.classification.value] += 1
            entry["structure"] = {
                "bias": structure.bias.value,
                "confirmed_swings": len(structure.confirmed_swings),
                "swing_counts": counts,
                "confirmed_breaks": len(structure.breaks),
            }
            if is_decision:
                entry["structure"]["recent_breaks"] = [
                    {
                        "kind": event.kind.value,
                        "direction": event.direction.value,
                        "level": _number(event.level),
                        "confirmed_at": event.confirmed_at.isoformat(),
                    }
                    for event in structure.breaks[-2:]
                ]
        levels = item.levels
        if levels is not None:
            nearest = 3 if is_decision else 2
            entry["levels"] = {
                "supports": len(levels.supports),
                "resistances": len(levels.resistances),
                "nearest_supports": [
                    {"price": _number(level.price), "touches": level.touch_count,
                     "strength": _number(level.strength_score, 1)}
                    for level in levels.supports[:nearest]
                ],
                "nearest_resistances": [
                    {"price": _number(level.price), "touches": level.touch_count,
                     "strength": _number(level.strength_score, 1)}
                    for level in levels.resistances[:nearest]
                ],
            }
        zones = item.zones
        if zones is not None and is_decision:
            entry["zones"] = {
                "confirmed": len(zones.confirmed_zones),
                "developing_unconfirmed": len(zones.developing_zones),
                "confirmed_zones": [
                    {
                        "direction": zone.direction.value if zone.direction else "UNKNOWN",
                        "low": _number(zone.low),
                        "high": _number(zone.high),
                        "freshness": zone.freshness.value,
                        "retests": zone.retest_count,
                        "invalidated_at": zone.invalidated_at.isoformat() if zone.invalidated_at else None,
                    }
                    for zone in zones.confirmed_zones[:5]
                ],
                "developing_zones": [
                    {
                        "direction": zone.direction.value if zone.direction else "UNRESOLVED",
                        "low": _number(zone.low),
                        "high": _number(zone.high),
                        "state": "DEVELOPING_UNCONFIRMED",
                    }
                    for zone in zones.developing_zones[:3]
                ],
            }
        timeframes.append(entry)
    scenarios = []
    for scenario in snapshot.scenarios:
        entry_ref = scenario.entry_reference
        stop_ref = scenario.stop_loss_reference
        scenarios.append({
            "kind": scenario.kind.value,
            "status": scenario.status.value,
            "direction": scenario.direction.value,
            "decision_timeframe": scenario.decision_timeframe.value,
            "entry": None if entry_ref is None else [_number(entry_ref.low), _number(entry_ref.high)],
            "stop": None if stop_ref is None else [_number(stop_ref.low), _number(stop_ref.high)],
            "targets": [[_number(ref.low), _number(ref.high)] for ref in scenario.target_references],
            "risk_reward": _number(scenario.risk_reward, 3),
            "supporting_evidence": len(scenario.supporting_evidence_ids),
            "conflicting_evidence": len(scenario.conflicting_evidence_ids),
            "failure_reasons": list(scenario.failure_reasons[:2]),
        })
    primary = _primary_scenario(scenarios)
    recommended_action = ("BUY" if primary["kind"] == "BULLISH" else "SELL") if primary else "WAIT"
    payload: dict[str, Any] = {
        "symbol": report.symbol,
        "decision_timeframe": snapshot.decision_timeframe.value,
        "as_of_utc": report.as_of.isoformat(),
        "current_price": _number(decision_item.latest_close) if decision_item is not None else None,
        "upcoming_events": [_event_payload(event) for event in tuple(events or ())[:8]],
        "summary": {
            "state": summary.state.value,
            "direction": summary.direction.value,
            "confluence_score": _number(summary.confluence_score),
            "explanation": summary.explanation,
            "stale_timeframes": [tf.value for tf in summary.stale_timeframes],
            "missing_timeframes": [tf.value for tf in summary.missing_timeframes],
            "conflict_count": len(summary.conflicts),
            "source_conflict": summary.source_conflict,
        },
        "timeframes": timeframes,
        "scenarios": scenarios,
        "primary_scenario": primary,
        "recommended_action": recommended_action,
        "backtest": None,
        "instructions": (
            "Give one very simple suggestion in Persian (Farsi) with Persian script only and no English words, "
            "for a user who does not know technical analysis. "
            "Use only prices, levels, scenario numbers and events in this payload; never invent a price, number or news event. "
            "Set action exactly to recommended_action. "
            "If action is BUY or SELL, take entry, stop_loss and take_profit from primary_scenario entry, stop and first target; "
            "write target as one complete Persian sentence that contains either «بالا می‌رود» or «پایین می‌رود» and the first target price, for example «تا حدود 3660 بالا می‌رود» or «تا حدود 3648 پایین می‌رود». "
            "If action is WAIT, leave entry, stop_loss and take_profit as empty strings and write target as one short Persian sentence that says no clear direction or price target exists now. "
            "Write news as one or two short Persian sentences about upcoming_events with impact high and say if each one can push gold up or down; "
            "if upcoming_events is empty, say in Persian that no important news data is available right now. "
            "Write summary as one or two short Persian reason sentences with common words only; do not mention scenario numbers or ids. "
            "Write caveats as one to three short Persian risk notes. Keep numbers as digits. "
            "Return JSON with keys: action (BUY, SELL or WAIT), summary, entry, stop_loss, take_profit, target, news, caveats."
        ),
    }
    backtest = snapshot.backtest
    if backtest is not None:
        metrics = backtest.overall
        payload["backtest"] = {
            "decision_timeframe": backtest.evaluation_timeframes[0].value if backtest.evaluation_timeframes else None,
            "hypothetical": True,
            "trades": metrics.total_trades,
            "win_rate": _number(metrics.win_rate, 4),
            "profit_factor": _number(metrics.profit_factor, 3),
            "average_r_multiple": _number(metrics.average_r_multiple, 4),
            "warnings": list(backtest.warnings[:1]),
        }
    return payload
