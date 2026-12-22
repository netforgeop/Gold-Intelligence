"""Strict deterministic validation of trade setups produced by the strategy engine.

The validator never invents prices. Entry, stop and targets must come from observed
levels/zones/swings or volatility-based stop bounds. Expired, mis-sided, too-tight,
too-wide, already-reached or low-reward setups are rejected and produce WAIT.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from enum import Enum
import math
from typing import Any, Sequence

from gold_intelligence.market_data.models import Candle, Timeframe

from .multi_timeframe_models import Direction, MultiTimeframeReport
from .structure import SwingKind
from .strategies.base import PriceZone, StrategyResult
from .strategies.engine import StrategyEvaluation
from .zones import ZoneDirection, ZoneFreshness


class Action(str, Enum):
    BUY = "BUY"
    SELL = "SELL"
    WAIT = "WAIT"


class EntryType(str, Enum):
    MARKET = "MARKET"
    PENDING = "PENDING"
    NONE = "NONE"


class EvidenceQuality(str, Enum):
    HIGH = "HIGH"
    MEDIUM = "MEDIUM"
    LOW = "LOW"
    NONE = "NONE"


REASON_TEXT_FA = {
    "DATA_STALE": "داده تایم‌فریم انتخابی تازه یا کامل نیست.",
    "NO_CONSENSUS": "استراتژی‌ها هم‌نظر نیستند یا شواهد کافی نیست.",
    "STRATEGY_CONFLICT": "استراتژی‌های صعودی و نزولی با هم تناقض دارند.",
    "HIGHER_TIMEFRAME_CONFLICT": "جهت ستاپ خلاف روند تایم‌فریم بالاتر است.",
    "LOW_EVIDENCE_QUALITY": "کیفیت شواهد برای ورود کافی نیست.",
    "NO_ENTRY_LEVEL": "سطح یا ناحیه ورود معتبری نزدیک قیمت نیست.",
    "ENTRY_TOO_FAR": "ناحیه ورود از قیمت فعلی خیلی دور است.",
    "ENTRY_ZONE_BROKEN": "قیمت از ناحیه ورود عبور کرده و ستاپ منقضی شده است.",
    "INVALID_STOP": "حد ضرر ساختاری معتبری وجود ندارد.",
    "STOP_TOO_WIDE": "حد ضرر از سقف مجاز مبتنی بر ATR دورتر است.",
    "TARGET_ALREADY_REACHED": "قیمت فعلی از هدف عبور کرده و ستاپ منقضی شده است.",
    "INSUFFICIENT_RISK_REWARD": "نسبت ریسک به ریوارد با احتساب هزینه‌ها به حداقل لازم نمی‌رسد.",
    "INSUFFICIENT_TARGET_DISTANCE": "فاصله هدف پس از کسر هزینه‌ها کافی نیست.",
    "NO_TARGET": "هدف ساختاری معتبری در جهت ستاپ وجود ندارد.",
    "EXPIRED": "زمان اعتبار ستاپ تمام شده است.",
    "NO_SETUP": "ستاپ معتبری وجود ندارد.",
}


@dataclass(frozen=True, slots=True)
class TradeSetupConfig:
    min_risk_reward: float = 1.5
    min_stop_atr: float = 0.7
    max_stop_atr: float = 3.0
    stop_buffer_atr: float = 0.2
    min_target_distance_atr: float = 0.6
    market_entry_atr: float = 0.35
    max_pending_distance_atr: float = 2.5
    pending_invalidation_buffer_atr: float = 0.3
    slippage_price_units: float = 0.0
    commission_per_unit_per_side: float = 0.0
    spread_fallback_price_units: float = 0.0
    max_setup_age_bars: int = 5
    max_targets: int = 3
    htf_conflict_blocks: bool = True
    htf_min_block_weight: float = 0.4
    projection_atr_multiples: tuple[float, ...] = (1.25, 2.0, 3.0, 4.0)
    min_projection_bars: int = 10

    def __post_init__(self) -> None:
        for value in (self.min_risk_reward, self.min_stop_atr, self.max_stop_atr, self.max_targets):
            if not math.isfinite(value) or value <= 0:
                raise ValueError("risk/reward and stop/target settings must be finite and positive")
        if self.min_stop_atr >= self.max_stop_atr:
            raise ValueError("min_stop_atr must be smaller than max_stop_atr")
        for value in (self.stop_buffer_atr, self.min_target_distance_atr, self.market_entry_atr,
                      self.max_pending_distance_atr, self.pending_invalidation_buffer_atr,
                      self.slippage_price_units, self.commission_per_unit_per_side,
                      self.spread_fallback_price_units):
            if not math.isfinite(value) or value < 0:
                raise ValueError("cost and distance settings must be finite and non-negative")
        if self.max_setup_age_bars < 1 or not 1 <= self.max_targets <= 3:
            raise ValueError("expiry bars and target count must be in range")
        if (not self.projection_atr_multiples
                or any(not math.isfinite(value) or value <= 0 for value in self.projection_atr_multiples)
                or self.min_projection_bars < 2):
            raise ValueError("projection targets need positive ATR multiples and enough bars")


@dataclass(frozen=True, slots=True)
class TargetLevel:
    label: str
    price: float
    source: str
    risk_reward: float


@dataclass(frozen=True, slots=True)
class TradeSetup:
    symbol: str
    timeframe: Timeframe
    as_of: datetime
    action: Action
    valid: bool
    entry_type: EntryType
    entry_low: float | None
    entry_high: float | None
    entry_price: float | None
    stop_loss: float | None
    targets: tuple[TargetLevel, ...]
    risk_reward: float | None
    expiration_utc: datetime | None
    invalidation: str
    supporting_strategies: tuple[str, ...]
    contradicting_strategies: tuple[str, ...]
    regime: str
    volatility: str
    evidence_quality: str
    reasons: tuple[str, ...]
    explanation_fa: str
    bid: float | None = None
    ask: float | None = None
    spread: float | None = None
    strategy_votes: tuple[tuple[str, str, float], ...] = ()

    def as_dict(self) -> dict[str, Any]:
        return {
            "action": self.action.value,
            "valid": self.valid,
            "entry_type": self.entry_type.value,
            "entry_low": self.entry_low,
            "entry_high": self.entry_high,
            "entry_price": self.entry_price,
            "stop_loss": self.stop_loss,
            "targets": [
                {"label": target.label, "price": target.price, "source": target.source,
                 "risk_reward": target.risk_reward}
                for target in self.targets
            ],
            "risk_reward": self.risk_reward,
            "expiration_utc": self.expiration_utc.isoformat() if self.expiration_utc else None,
            "invalidation": self.invalidation,
            "supporting_strategies": list(self.supporting_strategies),
            "contradicting_strategies": list(self.contradicting_strategies),
            "regime": self.regime,
            "volatility": self.volatility,
            "evidence_quality": self.evidence_quality,
            "reasons": list(self.reasons),
            "explanation_fa": self.explanation_fa,
            "bid": self.bid,
            "ask": self.ask,
            "spread": self.spread,
            "strategy_votes": [
                {"strategy": name, "direction": direction, "confidence": confidence}
                for name, direction, confidence in self.strategy_votes
            ],
        }


def build_trade_setup(
    report: MultiTimeframeReport,
    evaluation: StrategyEvaluation,
    candles_by_timeframe: dict[Timeframe, Sequence[Candle]] | Sequence[Candle],
    decision_timeframe: Timeframe,
    *,
    as_of: datetime | None = None,
    symbol: str | None = None,
    bid: float | None = None,
    ask: float | None = None,
    spread: float | None = None,
    config: TradeSetupConfig | None = None,
) -> TradeSetup:
    cfg = config or TradeSetupConfig()
    cutoff = (as_of or evaluation.as_of).astimezone(timezone.utc)
    sym = symbol or report.symbol
    votes = evaluation.votes()
    stream = (candles_by_timeframe.get(decision_timeframe) or ()
              if isinstance(candles_by_timeframe, dict)
              else tuple(candles_by_timeframe))
    try:
        item = report.for_timeframe(decision_timeframe)
    except StopIteration:
        return _wait(sym, decision_timeframe, cutoff, evaluation, votes, "DATA_STALE",
                     bid=bid, ask=ask, spread=spread, cfg=cfg)
    spread_units = _resolve_spread(bid, ask, spread, cfg)
    item_close = item.latest_close
    eff_bid = bid if bid is not None else (item_close - spread_units / 2 if item_close is not None else None)
    eff_ask = ask if ask is not None else (item_close + spread_units / 2 if item_close is not None else None)
    mid = ((eff_bid + eff_ask) / 2 if eff_bid is not None and eff_ask is not None else item_close)
    context = dict(symbol=sym, timeframe=decision_timeframe, as_of=cutoff, bid=eff_bid, ask=eff_ask,
                   spread=spread_units)

    def wait(reason: str) -> TradeSetup:
        return _wait(sym, decision_timeframe, cutoff, evaluation, votes, reason, bid=eff_bid,
                     ask=eff_ask, spread=spread_units, cfg=cfg)

    if not evaluation.data_fresh or not stream or item_close is None or mid is None:
        return wait("DATA_STALE")
    atr = evaluation.regime.atr if evaluation.regime.atr is not None else item.atr
    if atr is None or atr <= 0:
        return wait("DATA_STALE")
    if evaluation.consensus is Direction.NEUTRAL:
        directions = {vote[1] for vote in votes}
        return wait("STRATEGY_CONFLICT" if len(directions) > 1 else "NO_CONSENSUS")
    if evaluation.evidence_quality == "NONE":
        return wait("LOW_EVIDENCE_QUALITY")
    direction = evaluation.consensus
    action = Action.BUY if direction is Direction.BULLISH else Action.SELL
    if (cfg.htf_conflict_blocks
            and evaluation.higher_timeframe_direction in (Direction.BULLISH, Direction.BEARISH)
            and evaluation.higher_timeframe_direction is not direction
            and evaluation.higher_timeframe_weight >= cfg.htf_min_block_weight):
        return wait("HIGHER_TIMEFRAME_CONFLICT")
    supported = [result for result in evaluation.results
                 if result.applicable and result.direction is direction
                 and result.strategy in evaluation.supporting]
    if not supported:
        return wait("NO_CONSENSUS")
    if (cfg.htf_conflict_blocks
            and evaluation.higher_timeframe_direction not in (Direction.BULLISH, Direction.BEARISH)
            and evaluation.regime.primary.value in ("TREND_UP", "TREND_DOWN")):
        regime_direction = (Direction.BULLISH if evaluation.regime.primary.value == "TREND_UP"
                            else Direction.BEARISH)
        if regime_direction is not direction:
            return wait("HIGHER_TIMEFRAME_CONFLICT")
    buy_price, sell_price = eff_ask, eff_bid
    if buy_price is None or sell_price is None:
        return wait("DATA_STALE")
    executable = buy_price if direction is Direction.BULLISH else sell_price

    zone_candidates: list[tuple[float, PriceZone, str]] = []
    broken_zone = False
    for result in supported:
        for zone in result.entry_zones:
            if direction is Direction.BULLISH and zone.low > executable:
                broken_zone = True
                continue
            if direction is Direction.BEARISH and zone.high < executable:
                broken_zone = True
                continue
            distance = _zone_distance(direction, zone, executable)
            if distance is not None:
                zone_candidates.append((distance, zone, result.strategy))
    if not zone_candidates:
        if broken_zone:
            return wait("ENTRY_ZONE_BROKEN")
        fallback = _level_zone(direction, item, executable, atr)
        if fallback is not None:
            zone_candidates.append((fallback[0], fallback[1], fallback[2]))
    if not zone_candidates:
        return wait("NO_ENTRY_LEVEL")
    distance, zone, _source = min(zone_candidates, key=lambda entry: entry[0])
    if distance > cfg.max_pending_distance_atr * atr:
        return wait("ENTRY_TOO_FAR")

    if distance <= cfg.market_entry_atr * atr:
        entry_type = EntryType.MARKET
        entry_price = executable
        entry_low = round(entry_price, 5)
        entry_high = round(entry_price, 5)
    else:
        entry_type = EntryType.PENDING
        entry_price = zone.high if direction is Direction.BULLISH else zone.low
        entry_low, entry_high = round(zone.low, 5), round(zone.high, 5)
        buffer = cfg.pending_invalidation_buffer_atr * atr
        if direction is Direction.BULLISH and mid < zone.low - buffer:
            return wait("ENTRY_ZONE_BROKEN")
        if direction is Direction.BEARISH and mid > zone.high + buffer:
            return wait("ENTRY_ZONE_BROKEN")
    entry_price = round(entry_price, 5)

    stop, stop_note = _resolve_stop(direction, entry_price, supported, item, atr, cfg)
    if stop_note == "STOP_TOO_WIDE":
        return wait("STOP_TOO_WIDE")
    if stop is None:
        return wait("INVALID_STOP")
    if stop <= 0 or (direction is Direction.BULLISH and stop >= entry_price) or (
            direction is Direction.BEARISH and stop <= entry_price):
        return wait("INVALID_STOP")

    cost = spread_units + 2 * cfg.commission_per_unit_per_side + 2 * cfg.slippage_price_units
    risk_total = abs(entry_price - stop) + cost
    candidates = _target_candidates(direction, entry_price, item)
    if not candidates:
        return wait("NO_TARGET")
    clean: list[tuple[float, str]] = []
    passed_exists = False
    for price, source in candidates:
        if (direction is Direction.BULLISH and mid >= price) or (
                direction is Direction.BEARISH and mid <= price):
            passed_exists = True
            continue
        clean.append((price, source))
    if not clean:
        closed = tuple(
            candle for candle in stream
            if isinstance(candle, Candle)
            and candle.timestamp + timedelta(seconds=decision_timeframe.seconds) <= cutoff
        )
        clean = _projection_targets(direction, entry_price, executable, atr, closed, cfg)
        if not clean:
            return wait("TARGET_ALREADY_REACHED" if passed_exists else "NO_TARGET")
    candidates = clean
    qualified: list[tuple[float, str, float]] = []
    any_distance_ok = False
    for price, source in candidates:
        reward_distance = (price - entry_price) if direction is Direction.BULLISH else (entry_price - price)
        net_reward = reward_distance - cost
        if net_reward + 1e-12 < cfg.min_target_distance_atr * atr:
            continue
        any_distance_ok = True
        rr = net_reward / risk_total if risk_total > 0 else 0.0
        if rr + 1e-9 < cfg.min_risk_reward:
            continue
        qualified.append((price, source, round(rr, 2)))
    if not qualified:
        return wait("INSUFFICIENT_RISK_REWARD" if any_distance_ok else "INSUFFICIENT_TARGET_DISTANCE")
    qualified.sort(key=lambda entry: entry[0], reverse=direction is Direction.BEARISH)
    selected = qualified[:cfg.max_targets]
    targets = tuple(
        TargetLevel(label=f"TP{index}", price=round(price, 5), source=source, risk_reward=rr)
        for index, (price, source, rr) in enumerate(selected, start=1)
    )
    tp1 = targets[0].price
    if direction is Direction.BULLISH and mid >= tp1:
        return wait("TARGET_ALREADY_REACHED")
    if direction is Direction.BEARISH and mid <= tp1:
        return wait("TARGET_ALREADY_REACHED")
    if direction is Direction.BULLISH and mid <= stop:
        return wait("ENTRY_ZONE_BROKEN")
    if direction is Direction.BEARISH and mid >= stop:
        return wait("ENTRY_ZONE_BROKEN")
    expiration = cutoff + timedelta(seconds=decision_timeframe.seconds * cfg.max_setup_age_bars)
    invalidation = supported[0].invalidation
    invalidation_fa = (f"بسته شدن قیمت {'زیر' if direction is Direction.BULLISH else 'بالای'} "
                       f"حد ضرر {stop:g} ستاپ را باطل می‌کند.")
    reasons = (stop_note,) if stop_note else ()
    explanation = _valid_explanation(action, entry_type, entry_low, entry_high, entry_price, stop,
                                     targets, invalidation_fa)
    return TradeSetup(
        action=action, valid=True, entry_type=entry_type, entry_low=entry_low, entry_high=entry_high,
        entry_price=entry_price, stop_loss=round(stop, 5), targets=targets,
        risk_reward=targets[0].risk_reward, expiration_utc=expiration, invalidation=invalidation,
        supporting_strategies=tuple(evaluation.supporting),
        contradicting_strategies=tuple(evaluation.contradicting),
        regime=evaluation.regime.primary.value, volatility=evaluation.regime.volatility.value,
        evidence_quality=evaluation.evidence_quality, reasons=reasons,
        explanation_fa=explanation, strategy_votes=votes, **context,
    )


def _resolve_spread(bid: float | None, ask: float | None, spread: float | None,
                    cfg: TradeSetupConfig) -> float:
    if spread is not None and math.isfinite(spread) and spread >= 0:
        return float(spread)
    if bid is not None and ask is not None and ask >= bid:
        return float(ask - bid)
    return float(cfg.spread_fallback_price_units)


def _zone_distance(direction: Direction, zone: PriceZone, executable: float) -> float | None:
    if direction is Direction.BULLISH:
        if zone.low > executable:
            return None
        return max(0.0, executable - zone.high)
    if zone.high < executable:
        return None
    return max(0.0, zone.low - executable)


def _level_zone(direction: Direction, item: Any, executable: float,
                atr: float) -> tuple[float, PriceZone, str] | None:
    levels = item.levels
    if levels is None:
        return None
    if direction is Direction.BULLISH:
        candidates = [level for level in levels.supports if level.price <= executable]
        if not candidates:
            return None
        level = max(candidates, key=lambda item_: item_.price)
        zone = PriceZone(round(level.price - atr * 0.15, 5), round(level.price + atr * 0.15, 5),
                         "CONFIRMED_SUPPORT", f"confirmed support {level.price:g}")
    else:
        candidates = [level for level in levels.resistances if level.price >= executable]
        if not candidates:
            return None
        level = min(candidates, key=lambda item_: item_.price)
        zone = PriceZone(round(level.price - atr * 0.15, 5), round(level.price + atr * 0.15, 5),
                         "CONFIRMED_RESISTANCE", f"confirmed resistance {level.price:g}")
    return _zone_distance(direction, zone, executable), zone, "confirmed_level"


def _resolve_stop(direction: Direction, entry_price: float, supported: Sequence[StrategyResult],
                  item: Any, atr: float, cfg: TradeSetupConfig) -> tuple[float | None, str]:
    candidate_stops = [result.stop_level for result in supported if result.stop_level is not None]
    structure = item.structure
    swings = structure.confirmed_swings if structure is not None else ()
    if direction is Direction.BULLISH:
        valid = [stop for stop in candidate_stops if stop < entry_price]
        if valid:
            raw = max(valid)
        else:
            lows = [swing.price for swing in swings if swing.kind is SwingKind.LOW and swing.price < entry_price]
            if not lows:
                return None, "INVALID_STOP"
            raw = max(lows) - cfg.stop_buffer_atr * atr
        distance = entry_price - raw
        if distance < cfg.min_stop_atr * atr:
            return entry_price - cfg.min_stop_atr * atr, "STOP_WIDENED_TO_MIN_ATR"
        if distance > cfg.max_stop_atr * atr:
            return None, "STOP_TOO_WIDE"
        return raw, ""
    valid = [stop for stop in candidate_stops if stop > entry_price]
    if valid:
        raw = min(valid)
    else:
        highs = [swing.price for swing in swings if swing.kind is SwingKind.HIGH and swing.price > entry_price]
        if not highs:
            return None, "INVALID_STOP"
        raw = min(highs) + cfg.stop_buffer_atr * atr
    distance = raw - entry_price
    if distance < cfg.min_stop_atr * atr:
        return entry_price + cfg.min_stop_atr * atr, "STOP_WIDENED_TO_MIN_ATR"
    if distance > cfg.max_stop_atr * atr:
        return None, "STOP_TOO_WIDE"
    return raw, ""


def _projection_targets(direction: Direction, entry_price: float, executable: float, atr: float,
                        closed: Sequence[Candle], cfg: TradeSetupConfig) -> list[tuple[float, str]]:
    """Volatility-projection targets for trends making new highs/lows with no opposing level ahead."""
    if len(closed) < cfg.min_projection_bars:
        return []
    targets: list[tuple[float, str]] = []
    for multiple in cfg.projection_atr_multiples:
        if direction is Direction.BULLISH:
            price = entry_price + multiple * atr
            if price <= executable:
                continue
        else:
            price = entry_price - multiple * atr
            if price <= 0 or price >= executable:
                continue
        targets.append((round(price, 5), f"ATR projection {multiple:g}xATR"))
    return targets


def _target_candidates(direction: Direction, entry_price: float, item: Any) -> list[tuple[float, str]]:
    candidates: set[tuple[float, str]] = set()
    levels = item.levels
    zones = item.zones
    structure = item.structure
    if direction is Direction.BULLISH:
        if levels is not None:
            for level in levels.resistances:
                if level.price > entry_price:
                    candidates.add((round(level.price, 5), f"resistance {level.price:g}"))
        if zones is not None:
            for zone in zones.confirmed_zones:
                if zone.direction is ZoneDirection.SUPPLY and zone.freshness is not ZoneFreshness.INVALIDATED and zone.low > entry_price:
                    candidates.add((round(zone.low, 5), f"supply zone {zone.low:g}-{zone.high:g}"))
        if structure is not None:
            for swing in structure.confirmed_swings:
                if swing.kind is SwingKind.HIGH and swing.price > entry_price:
                    candidates.add((round(swing.price, 5), f"confirmed swing high {swing.price:g}"))
    else:
        if levels is not None:
            for level in levels.supports:
                if level.price < entry_price:
                    candidates.add((round(level.price, 5), f"support {level.price:g}"))
        if zones is not None:
            for zone in zones.confirmed_zones:
                if zone.direction is ZoneDirection.DEMAND and zone.freshness is not ZoneFreshness.INVALIDATED and zone.high < entry_price:
                    candidates.add((round(zone.high, 5), f"demand zone {zone.low:g}-{zone.high:g}"))
        if structure is not None:
            for swing in structure.confirmed_swings:
                if swing.kind is SwingKind.LOW and swing.price < entry_price:
                    candidates.add((round(swing.price, 5), f"confirmed swing low {swing.price:g}"))
    return sorted(candidates)


def _wait(symbol: str, timeframe: Timeframe, as_of: datetime, evaluation: StrategyEvaluation,
          votes: tuple[tuple[str, str, float], ...], reason: str, *, bid: float | None,
          ask: float | None, spread: float | None, cfg: TradeSetupConfig) -> TradeSetup:
    expiration = as_of + timedelta(seconds=timeframe.seconds * cfg.max_setup_age_bars)
    text = REASON_TEXT_FA.get(reason, REASON_TEXT_FA["NO_SETUP"])
    return TradeSetup(
        symbol=symbol, timeframe=timeframe, as_of=as_of, action=Action.WAIT, valid=False,
        entry_type=EntryType.NONE, entry_low=None, entry_high=None, entry_price=None,
        stop_loss=None, targets=(), risk_reward=None, expiration_utc=expiration,
        invalidation="No active setup; wait for a fresh validated signal.",
        supporting_strategies=tuple(evaluation.supporting),
        contradicting_strategies=tuple(evaluation.contradicting),
        regime=evaluation.regime.primary.value, volatility=evaluation.regime.volatility.value,
        evidence_quality=evaluation.evidence_quality, reasons=(reason,),
        explanation_fa=f"صبر کن. ستاپ معتبری برای خرید یا فروش وجود ندارد. دلیل: {text}",
        bid=bid, ask=ask, spread=spread, strategy_votes=votes,
    )


def _valid_explanation(action: Action, entry_type: EntryType, low: float | None, high: float | None,
                       entry: float, stop: float, targets: tuple[TargetLevel, ...],
                       invalidation: str) -> str:
    side = "خرید" if action is Action.BUY else "فروش"
    tp_text = "، ".join(f"{target.label}: {target.price:g} (R:R {target.risk_reward:.2f})" for target in targets)
    if entry_type is EntryType.MARKET:
        head = f"{side} فوری با قیمت بازار نزدیک {entry:g}."
    else:
        head = (f"ستاپ {side} معلق است و ورود فوری نیست. فقط بعد از برگشت قیمت به ناحیه "
                f"{low:g} تا {high:g} وارد شو.")
    return (f"{head} حد ضرر {stop:g}. اهداف: {tp_text}. "
            f"شرط ابطال: {invalidation}")
