"""Optional cloud enrichment payloads and update records for the dashboard."""
from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime
import re
from typing import Any

from gold_intelligence.analysis.trade_setup import Action, TradeSetup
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


def _setup_payload(setup: TradeSetup | None) -> dict[str, Any]:
    if setup is None:
        return {
            "action": "WAIT", "valid": False, "entry_type": "NONE", "entry_low": None,
            "entry_high": None, "entry_price": None, "stop_loss": None, "targets": [],
            "risk_reward": None, "expiration_utc": None,
            "invalidation": "No validated setup is available.",
            "supporting_strategies": [], "contradicting_strategies": [],
            "regime": "UNDEFINED", "volatility": "UNKNOWN", "evidence_quality": "NONE",
            "reasons": ["NO_SETUP"],
            "explanation_fa": "صبر کن. ستاپ معتبری برای خرید یا فروش وجود ندارد.",
            "bid": None, "ask": None, "spread": None, "strategy_votes": [],
        }
    return setup.as_dict()


def build_technical_snapshot(snapshot: Any, *, events: Any = None) -> dict[str, Any]:
    """Build a bounded, read-only payload for the AI analyst.

    Contains deterministic analysis, independent strategy results and the validated
    trade setup only. No credentials, account data or raw candle history are sent.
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
            "rsi": _number(item.rsi, 3),
            "atr": _number(item.atr, 3),
        }
        structure = item.structure
        if structure is not None:
            entry["structure"] = {
                "bias": structure.bias.value,
                "confirmed_swings": len(structure.confirmed_swings),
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
                "supports": [
                    {"price": _number(level.price), "touches": level.touch_count}
                    for level in levels.supports[:nearest]
                ],
                "resistances": [
                    {"price": _number(level.price), "touches": level.touch_count}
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
                    }
                    for zone in zones.confirmed_zones[:5]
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
            "entry": None if entry_ref is None else [_number(entry_ref.low), _number(entry_ref.high)],
            "stop": None if stop_ref is None else [_number(stop_ref.low), _number(stop_ref.high)],
            "targets": [[_number(ref.low), _number(ref.high)] for ref in scenario.target_references],
            "risk_reward": _number(scenario.risk_reward, 3),
            "supporting_evidence": len(scenario.supporting_evidence_ids),
            "conflicting_evidence": len(scenario.conflicting_evidence_ids),
            "failure_reasons": list(scenario.failure_reasons[:2]),
        })
    evaluation = getattr(snapshot, "strategy_evaluation", None)
    setup = getattr(snapshot, "trade_setup", None)
    setup_payload = _setup_payload(setup)
    recommended_action = setup_payload["action"]
    strategies = []
    if evaluation is not None:
        for result in evaluation.results:
            strategies.append({
                "strategy": result.strategy,
                "category": result.category.value,
                "direction": result.direction.value,
                "pattern": result.pattern.value,
                "applicable": result.applicable,
                "confidence": result.confidence,
                "freshness": result.freshness,
                "entry_zones": [[_number(zone.low), _number(zone.high)] for zone in result.entry_zones],
                "stop_level": _number(result.stop_level),
                "supporting": list(result.supporting[:4]),
                "contradicting": list(result.contradicting[:4]),
                "explanation": result.explanation[:220],
            })
    consensus = {
        "direction": evaluation.consensus.value if evaluation is not None else "NEUTRAL",
        "supporting": list(evaluation.supporting) if evaluation is not None else [],
        "contradicting": list(evaluation.contradicting) if evaluation is not None else [],
        "evidence_quality": evaluation.evidence_quality if evaluation is not None else "NONE",
        "quality_score": evaluation.quality_score if evaluation is not None else 0.0,
        "higher_timeframe_direction": (evaluation.higher_timeframe_direction.value
                                       if evaluation is not None else "UNKNOWN"),
        "higher_timeframe_weight": evaluation.higher_timeframe_weight if evaluation is not None else 0.0,
        "explanation": evaluation.explanation[:600] if evaluation is not None else "No strategy evaluation is available.",
    }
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
        },
        "market_regime": {
            "primary": evaluation.regime.primary.value if evaluation is not None else "UNDEFINED",
            "volatility": evaluation.regime.volatility.value if evaluation is not None else "UNKNOWN",
            "efficiency_ratio": _number(evaluation.regime.efficiency_ratio, 3) if evaluation is not None else None,
            "atr_ratio": _number(evaluation.regime.atr_ratio, 3) if evaluation is not None else None,
            "explanation": evaluation.regime.explanation[:300] if evaluation is not None else "",
        },
        "timeframes": timeframes,
        "strategies": strategies,
        "strategy_consensus": consensus,
        "scenarios": scenarios,
        "trade_setup": setup_payload,
        "recommended_action": recommended_action,
        "backtest": None,
        "instructions": (
            "You are a careful, evidence-based gold (XAUUSD) trading analyst writing for a non-expert in Persian (Farsi). "
            "Use ONLY the strategy results, validated trade_setup, prices and events in this payload; never invent a price, number or news event. "
            "Set action exactly to trade_setup.action. Copy entry, stop_loss and take_profit from trade_setup only: "
            "for MARKET use entry_price, for PENDING use entry_low - entry_high, stop_loss as given, take_profit = targets[0].price. Never change these numbers. "
            "If trade_setup.valid is false or action is WAIT: leave entry, stop_loss and take_profit as empty strings, "
            "explain why waiting is correct using trade_setup.reasons and strategy disagreements, and do not suggest buying or selling. "
            "Never describe a PENDING setup as an immediate trading opportunity. "
            "Write target as one complete Persian sentence: if BUY or SELL is valid, say where price goes toward targets[0] "
            "for example «تا حدود X بالا می‌رود» or «تا حدود Y پایین می‌رود»; if WAIT, say there is no valid target now. "
            "summary: one or two short Persian sentences explaining why the setup is valid or invalid, including disagreements between strategies when present. "
            "analysis: two or three short Persian sentences about market structure, regime, confirmed versus developing evidence, and MARKET versus PENDING entry. "
            "alternatives: one or two short Persian sentences about the main alternative scenario and what would confirm it. "
            "news: one or two short Persian sentences about upcoming_events with impact high and whether each can push gold up or down; "
            "if upcoming_events is empty, say no important news data is available now. "
            "caveats: one to three short Persian risk notes. Write only Persian script, no English words; keep numbers as digits. "
            "Return JSON with keys: action, summary, entry, stop_loss, take_profit, target, news, caveats, analysis, alternatives."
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


_ENGLISH_TERMS = {
    "bearish": "نزولی", "bullish": "صعودی", "pending": "معلق", "market": "بازار",
    "buy": "خرید", "sell": "فروش", "short": "فروش", "long": "خرید", "wait": "صبر",
    "breakout": "شکست", "range": "رِنج", "trend": "روند", "entry": "ورود",
    "false_breakout": "شکست جعلی", "order_block": "اردر بلاک", "liquidity_sweep": "جمع‌آوری نقدینگی",
    "fair_value_gap": "گپ قیمتی", "trend_up": "روند صعودی", "trend_down": "روند نزولی",
    "supply_demand": "عرضه و تقاضا", "mean_reversion": "بازگشت به میانگین",
    "trend_following": "استراتژی روندی", "fvg": "گپ قیمتی",
}
_ENGLISH_PHRASES = {"stop loss": "حد ضرر", "take profit": "حد سود"}


def _persianize(text: str) -> str:
    """Replace common English trading words so AI text stays Persian-only."""
    if not text:
        return text
    for phrase, replacement in _ENGLISH_PHRASES.items():
        text = re.sub(rf"\b{phrase}\b", replacement, text, flags=re.IGNORECASE)
    return re.sub(
        r"\b(" + "|".join(_ENGLISH_TERMS) + r")\b",
        lambda match: _ENGLISH_TERMS[match.group(1).lower()], text, flags=re.IGNORECASE,
    )


def align_advisor_with_setup(result: AdvisorResult, setup: TradeSetup | None) -> AdvisorResult:
    """Force AI output to agree with the validated deterministic trade setup.

    The model may explain the setup, but it cannot choose a different action or
    supply entry/stop/target numbers. An invalid or WAIT setup always stays WAIT.
    """
    if not result.available:
        return result
    valid = bool(
        setup is not None and setup.valid and setup.action in (Action.BUY, Action.SELL)
        and setup.entry_price is not None and setup.stop_loss is not None and setup.targets
    )
    if not valid:
        action = "WAIT"
        entry = stop = take = ""
        target = "حالا ستاپ معتبری نیست؛ صبر کن."
        explanation = (setup.explanation_fa if setup is not None
                       else "صبر کن. ستاپ معتبری برای خرید یا فروش وجود ندارد.")
    else:
        action = setup.action.value
        if (setup.entry_type.value == "PENDING" and setup.entry_low is not None
                and setup.entry_high is not None):
            entry = f"{setup.entry_low:g} - {setup.entry_high:g}"
        else:
            entry = f"{setup.entry_price:g}"
        stop = f"{setup.stop_loss:g}"
        take = f"{setup.targets[0].price:g}"
        direction_fa = "بالا" if action == "BUY" else "پایین"
        target = f"تا حدود {setup.targets[0].price:g} {direction_fa} می‌رود."
        explanation = setup.explanation_fa
    model_action = (result.action or "").upper()
    summary = result.summary or explanation
    if model_action != action:
        summary = explanation
    return replace(
        result, action=action, entry=entry, stop_loss=stop, take_profit=take,
        target=_persianize(target), summary=_persianize(summary),
        analysis=_persianize(result.analysis), alternatives=_persianize(result.alternatives),
        news=_persianize(result.news), caveats=tuple(_persianize(item) for item in result.caveats),
    )
