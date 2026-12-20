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


def build_technical_snapshot(snapshot: Any) -> dict[str, Any]:
    """Build a bounded, read-only technical payload for explanatory AI text.

    The payload contains deterministic analysis fields only (never credentials,
    account data or raw candle history). It must stay below the 50 KB adapter
    input limit. AI output cannot change any deterministic signal.
    """
    report = snapshot.report
    summary = report.summary
    timeframes = []
    for item in report.timeframes:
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
                "potential_unconfirmed_swings": len(structure.potential_swings),
                "confirmed_breaks": len(structure.breaks),
                "recent_breaks": [
                    {
                        "kind": event.kind.value,
                        "direction": event.direction.value,
                        "level": _number(event.level),
                        "confirmed_at": event.confirmed_at.isoformat(),
                    }
                    for event in structure.breaks[-3:]
                ],
            }
        levels = item.levels
        if levels is not None:
            entry["levels"] = {
                "supports": len(levels.supports),
                "resistances": len(levels.resistances),
                "nearest_supports": [
                    {"price": _number(level.price), "touches": level.touch_count,
                     "strength": _number(level.strength_score, 1)}
                    for level in levels.supports[:3]
                ],
                "nearest_resistances": [
                    {"price": _number(level.price), "touches": level.touch_count,
                     "strength": _number(level.strength_score, 1)}
                    for level in levels.resistances[:3]
                ],
            }
        zones = item.zones
        if zones is not None:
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
            "supporting_evidence_ids": list(scenario.supporting_evidence_ids[:8]),
            "conflicting_evidence_ids": list(scenario.conflicting_evidence_ids[:8]),
            "failure_reasons": list(scenario.failure_reasons[:5]),
            "rationale": scenario.rationale,
        })
    payload: dict[str, Any] = {
        "symbol": report.symbol,
        "decision_timeframe": snapshot.decision_timeframe.value,
        "as_of_utc": report.as_of.isoformat(),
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
        "backtest": None,
        "instructions": (
            "Explain only this deterministic technical evidence for the selected timeframe. "
            "Do not predict prices, provide trading advice, invent facts, or claim certainty. "
            "Write the summary and every caveat in Persian (Farsi) using Persian script; keep numbers as digits. "
            "Return JSON with exactly a string summary and an array of string caveats."
        ),
    }
    backtest = snapshot.backtest
    if backtest is not None:
        metrics = backtest.overall
        payload["backtest"] = {
            "decision_timeframe": backtest.evaluation_timeframes[0].value if backtest.evaluation_timeframes else None,
            "out_of_sample_start": backtest.out_of_sample_start.isoformat(),
            "hypothetical": True,
            "signals_evaluated": backtest.signals_evaluated,
            "trades": metrics.total_trades,
            "wins": metrics.wins,
            "losses": metrics.losses,
            "win_rate": _number(metrics.win_rate, 4),
            "profit_factor": _number(metrics.profit_factor, 3),
            "expectancy_price_units": _number(metrics.expectancy_price_units, 4),
            "maximum_drawdown_price_units": _number(metrics.maximum_drawdown_price_units, 4),
            "gross_pnl_price_units": _number(metrics.gross_pnl_price_units, 4),
            "net_pnl_price_units": _number(metrics.net_pnl_price_units, 4),
            "average_r_multiple": _number(metrics.average_r_multiple, 4),
            "warnings": list(backtest.warnings[:3]),
            "assumptions": list(backtest.assumptions[:2]),
        }
    return payload
