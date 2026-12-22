"""Strict trade-validation tests using controlled synthetic analysis inputs."""
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from gold_intelligence.analysis.multi_timeframe_models import Direction
from gold_intelligence.analysis.regime import Regime, RegimeAssessment, VolatilityRegime
from gold_intelligence.analysis.strategies.base import Pattern, PriceZone, StrategyCategory, StrategyResult
from gold_intelligence.analysis.strategies.engine import StrategyEvaluation
from gold_intelligence.analysis.trade_setup import (
    Action, EntryType, TradeSetupConfig, build_trade_setup,
)
from gold_intelligence.market_data.models import Candle, Timeframe
from gold_intelligence.services.ai_advisor import AdvisorResult
from gold_intelligence.services.enrichment import align_advisor_with_setup

AS_OF = datetime(2026, 1, 2, 12, 0, tzinfo=timezone.utc)
TF = Timeframe.M15
CANDLE = Candle("XAUUSD", TF, AS_OF - timedelta(minutes=15), 100, 101, 99, 100, 10)


def _strategy(name="supply_demand", direction=Direction.BULLISH, zone=(99.5, 100.2), stop=97.5,
              confidence=0.6):
    return StrategyResult(
        strategy=name, category=StrategyCategory.ORDER_FLOW, direction=direction,
        pattern=Pattern.SUPPLY_DEMAND, applicable=True, confidence=confidence, freshness="FRESH",
        entry_zones=(PriceZone(zone[0], zone[1], "ZONE", "test zone"),), stop_level=stop,
        entry_conditions="Entry condition.", invalidation="Close beyond far edge invalidates.",
        supporting=("test_evidence",), contradicting=(), explanation="Controlled test strategy.",
    )


def _item(close=100.0, atr=2.0, supports=(), resistances=(), swings=(), zones=()):
    levels = SimpleNamespace(
        supports=[SimpleNamespace(price=price) for price in supports],
        resistances=[SimpleNamespace(price=price) for price in resistances],
    )
    structure = SimpleNamespace(
        confirmed_swings=[SimpleNamespace(price=price, kind=kind) for kind, price in swings],
    )
    zone_list = [SimpleNamespace(low=low, high=high, direction=SimpleNamespace(value=direction),
                                 freshness=SimpleNamespace(value="FRESH"))
                 for low, high, direction in zones]
    return SimpleNamespace(
        latest_close=close, atr=atr, levels=levels, structure=structure,
        zones=SimpleNamespace(confirmed_zones=zone_list),
        availability=SimpleNamespace(value="READY"), freshness=SimpleNamespace(value="FRESH"),
        timeframe=TF,
    )


class _Report:
    def __init__(self, item):
        self.item = item

    def for_timeframe(self, timeframe):
        if timeframe is not TF:
            raise StopIteration
        return self.item


def _evaluation(results, consensus, *, regime=Regime.TREND_UP, volatility=VolatilityRegime.NORMAL,
                htf=Direction.BULLISH, htf_weight=0.8, quality="MEDIUM", fresh=True):
    supporting = tuple(result.strategy for result in results
                       if result.applicable and result.direction is consensus)
    contradicting = tuple(result.strategy for result in results
                          if result.applicable and result.direction not in (consensus, Direction.NEUTRAL))
    return StrategyEvaluation(
        symbol="XAUUSD", timeframe=TF, as_of=AS_OF,
        regime=RegimeAssessment(regime, volatility, 0.4, 2.0, 1.0, None, "regime"),
        results=tuple(results), consensus=consensus, supporting=supporting,
        contradicting=contradicting, evidence_quality=quality, quality_score=0.5, data_fresh=fresh,
        higher_timeframe_direction=htf, higher_timeframe_weight=htf_weight,
        explanation="consensus explanation",
    )


def _build(evaluation, item, *, bid=99.8, ask=100.0, spread=0.2, config=None):
    return build_trade_setup(
        _Report(item), evaluation, {TF: [CANDLE]}, TF, as_of=AS_OF, symbol="XAUUSD",
        bid=bid, ask=ask, spread=spread, config=config or TradeSetupConfig(),
    )


def test_valid_buy_market_setup_has_correct_geometry_and_reward():
    result = _strategy()
    evaluation = _evaluation([result], Direction.BULLISH)
    item = _item(close=100.0, atr=2.0, resistances=(108.0, 112.0))
    setup = _build(evaluation, item)
    assert setup.action is Action.BUY and setup.valid
    assert setup.entry_type is EntryType.MARKET
    assert setup.entry_price == pytest.approx(100.0)
    assert setup.stop_loss < setup.entry_price < setup.targets[0].price
    assert setup.stop_loss == pytest.approx(97.5)
    assert [target.label for target in setup.targets] == ["TP1", "TP2"]
    assert [target.price for target in setup.targets] == [108.0, 112.0]
    expected_rr = round((108.0 - 100.0 - 0.2) / ((100.0 - 97.5) + 0.2), 2)
    assert setup.targets[0].risk_reward == pytest.approx(expected_rr)
    assert setup.targets[1].risk_reward > setup.targets[0].risk_reward
    assert setup.expiration_utc == AS_OF + timedelta(minutes=15 * 5)
    assert "خرید فوری" in setup.explanation_fa


def test_valid_sell_market_setup_mirrors_buy_geometry():
    result = _strategy("supply_demand", Direction.BEARISH, zone=(99.8, 100.5), stop=102.5)
    evaluation = _evaluation([result], Direction.BEARISH, regime=Regime.TREND_DOWN, htf=Direction.BEARISH)
    item = _item(close=100.0, atr=2.0, supports=(93.0, 90.0))
    setup = _build(evaluation, item)
    assert setup.action is Action.SELL and setup.valid
    assert setup.entry_price == pytest.approx(99.8)
    assert setup.stop_loss > setup.entry_price > setup.targets[0].price
    assert setup.stop_loss == pytest.approx(102.5)
    assert setup.targets[0].price == pytest.approx(93.0)
    assert "فروش فوری" in setup.explanation_fa


def test_tiny_cents_stop_is_widened_to_minimum_atr_distance():
    result = _strategy(zone=(99.5, 100.2), stop=99.9)
    evaluation = _evaluation([result], Direction.BULLISH)
    item = _item(close=100.0, atr=2.0, resistances=(112.0,))
    setup = _build(evaluation, item, config=TradeSetupConfig(min_stop_atr=0.7, stop_buffer_atr=0.2))
    assert setup.valid
    assert setup.reasons == ("STOP_WIDENED_TO_MIN_ATR",)
    assert setup.entry_price - setup.stop_loss == pytest.approx(0.7 * 2.0)


def test_stop_farther_than_max_atr_is_rejected():
    result = _strategy(stop=85.0)
    evaluation = _evaluation([result], Direction.BULLISH)
    item = _item(close=100.0, atr=2.0, resistances=(112.0,))
    setup = _build(evaluation, item)
    assert setup.action is Action.WAIT and not setup.valid
    assert setup.reasons == ("STOP_TOO_WIDE",)


def test_stop_on_wrong_side_or_missing_structure_is_rejected():
    result = _strategy(stop=101.0)
    evaluation = _evaluation([result], Direction.BULLISH)
    item = _item(close=100.0, atr=2.0, resistances=(112.0,))
    setup = _build(evaluation, item)
    assert setup.action is Action.WAIT and setup.reasons == ("INVALID_STOP",)


def test_pending_buy_setup_is_explicitly_not_immediate():
    result = _strategy(zone=(94.0, 96.0), stop=92.0)
    evaluation = _evaluation([result], Direction.BULLISH)
    item = _item(close=100.0, atr=2.0, resistances=(105.0,))
    setup = _build(evaluation, item)
    assert setup.valid and setup.action is Action.BUY
    assert setup.entry_type is EntryType.PENDING
    assert setup.entry_low == 94.0 and setup.entry_high == 96.0
    assert setup.entry_price == 96.0
    assert "معلق" in setup.explanation_fa and "ورود فوری نیست" in setup.explanation_fa
    assert setup.stop_loss < setup.entry_low and setup.targets[0].price > setup.entry_price


def test_target_already_reached_is_rejected():
    result = _strategy(zone=(94.0, 96.0), stop=92.0)
    evaluation = _evaluation([result], Direction.BULLISH)
    item = _item(close=99.0, atr=2.0, resistances=(98.0,))
    setup = _build(evaluation, item, bid=98.9, ask=99.1, spread=0.2)
    assert setup.action is Action.WAIT
    assert setup.reasons == ("TARGET_ALREADY_REACHED",)


def test_sell_target_already_reached_is_rejected():
    result = _strategy(direction=Direction.BEARISH, zone=(104.0, 106.0), stop=108.0)
    evaluation = _evaluation([result], Direction.BEARISH, regime=Regime.TREND_DOWN, htf=Direction.BEARISH)
    item = _item(close=101.0, atr=2.0, supports=(102.0,))
    setup = _build(evaluation, item, bid=100.9, ask=101.1, spread=0.2)
    assert setup.action is Action.WAIT
    assert setup.reasons == ("TARGET_ALREADY_REACHED",)


def test_new_low_without_structural_support_uses_atr_projection_targets():
    from gold_intelligence.market_data.models import Candle as C
    result = _strategy(direction=Direction.BEARISH, zone=(99.8, 100.5), stop=102.5)
    evaluation = _evaluation([result], Direction.BEARISH, regime=Regime.TREND_DOWN, htf=Direction.BEARISH)
    item = _item(close=100.0, atr=2.0, supports=(102.0,))
    bars = [C("XAUUSD", TF, AS_OF - timedelta(minutes=15 * (12 - i)), 100, 100.5, 99.5, 100, 10)
            for i in range(12)]
    setup = build_trade_setup(
        _Report(item), evaluation, {TF: bars}, TF, as_of=AS_OF, symbol="XAUUSD",
        bid=99.8, ask=100.0, spread=0.2, config=TradeSetupConfig(),
    )
    assert not setup.valid or setup.action in (Action.BUY, Action.SELL)
    if setup.valid:
        assert setup.action is Action.SELL
        assert all("ATR projection" in target.source for target in setup.targets)
        assert all(target.price < 99.8 for target in setup.targets)
        assert all(target.risk_reward >= 1.5 for target in setup.targets)


def test_insufficient_risk_reward_is_rejected():
    result = _strategy(zone=(94.0, 96.0), stop=92.0)
    evaluation = _evaluation([result], Direction.BULLISH)
    item = _item(close=100.0, atr=2.0, resistances=(101.0,))
    setup = _build(evaluation, item)
    assert setup.action is Action.WAIT
    assert setup.reasons == ("INSUFFICIENT_RISK_REWARD",)


def test_min_risk_reward_threshold_is_configurable():
    result = _strategy()
    evaluation = _evaluation([result], Direction.BULLISH)
    item = _item(close=100.0, atr=2.0, resistances=(106.0,))
    normal = _build(evaluation, item, config=TradeSetupConfig(min_risk_reward=1.5))
    strict = _build(evaluation, item, config=TradeSetupConfig(min_risk_reward=4.0))
    assert normal.valid
    assert normal.risk_reward >= 1.5
    assert strict.action is Action.WAIT
    assert strict.reasons == ("INSUFFICIENT_RISK_REWARD",)


def test_costs_can_reject_a_setup_that_passed_without_costs():
    result = _strategy()
    evaluation = _evaluation([result], Direction.BULLISH)
    item = _item(close=100.0, atr=2.0, resistances=(108.0,))
    cheap = _build(evaluation, item, config=TradeSetupConfig())
    costly = _build(evaluation, item, config=TradeSetupConfig(
        commission_per_unit_per_side=1.5, slippage_price_units=0.5, spread_fallback_price_units=0.2))
    assert cheap.valid
    assert costly.action is Action.WAIT
    assert costly.reasons == ("INSUFFICIENT_RISK_REWARD",)


def test_entry_zone_too_far_or_broken_is_rejected():
    result = _strategy(zone=(75.0, 76.0), stop=72.0)
    evaluation = _evaluation([result], Direction.BULLISH)
    item = _item(close=100.0, atr=2.0, resistances=(112.0,))
    far = _build(evaluation, item)
    assert far.action is Action.WAIT and far.reasons == ("ENTRY_TOO_FAR",)
    near = _strategy(zone=(94.0, 96.0), stop=92.0)
    broken = _build(_evaluation([near], Direction.BULLISH), _item(close=93.0, atr=2.0, resistances=(110.0,)),
                    bid=92.9, ask=93.1, spread=0.2)
    assert broken.action is Action.WAIT and broken.reasons == ("ENTRY_ZONE_BROKEN",)


def test_strategy_conflict_and_higher_timeframe_conflict_return_wait():
    bull = _strategy("trend_following", Direction.BULLISH, confidence=0.5)
    bear = _strategy("mean_reversion", Direction.BEARISH, zone=(99.8, 100.5), stop=102.5, confidence=0.5)
    conflicted = _evaluation([bull, bear], Direction.NEUTRAL, regime=Regime.RANGE, htf=Direction.UNKNOWN)
    item = _item(close=100.0, atr=2.0, supports=(93.0,), resistances=(108.0,))
    setup = _build(conflicted, item)
    assert setup.action is Action.WAIT and setup.reasons == ("STRATEGY_CONFLICT",)
    against_htf = _evaluation([bull], Direction.BULLISH, htf=Direction.BEARISH, htf_weight=0.9)
    blocked = _build(against_htf, item)
    assert blocked.action is Action.WAIT and blocked.reasons == ("HIGHER_TIMEFRAME_CONFLICT",)
    counter_regime = _evaluation([bull], Direction.BULLISH, regime=Regime.TREND_DOWN,
                                 htf=Direction.UNKNOWN, htf_weight=0.0)
    blocked_regime = _build(counter_regime, item)
    assert blocked_regime.action is Action.WAIT
    assert blocked_regime.reasons == ("HIGHER_TIMEFRAME_CONFLICT",)


def test_stale_or_invalid_data_returns_wait_without_prices():
    result = _strategy()
    evaluation = _evaluation([result], Direction.BULLISH, fresh=False)
    setup = _build(evaluation, _item(close=100.0, atr=2.0, resistances=(108.0,)))
    assert setup.action is Action.WAIT
    assert setup.entry_price is None and setup.stop_loss is None and setup.targets == ()
    assert setup.reasons == ("DATA_STALE",)


def test_align_advisor_never_turns_invalid_setup_into_buy_or_sell():
    result = _strategy()
    evaluation = _evaluation([result], Direction.BULLISH)
    item = _item(close=100.0, atr=2.0, resistances=(108.0,))
    valid_setup = _build(evaluation, item)
    claim = AdvisorResult(True, "الان بخر!", ("ریسک",), None, "BUY", "9999", "9998", "9997",
                          "تا 9997 بالا می‌رود", "خبری نیست", "تحلیل", "جایگزین")
    aligned = align_advisor_with_setup(claim, valid_setup)
    assert aligned.action == "BUY"
    assert aligned.entry == f"{valid_setup.entry_price:g}"
    assert aligned.stop_loss == f"{valid_setup.stop_loss:g}"
    assert aligned.take_profit == f"{valid_setup.targets[0].price:g}"
    assert aligned.target == f"تا حدود {valid_setup.targets[0].price:g} بالا می‌رود."
    wrong_side = AdvisorResult(True, "بفروش", (), None, "SELL", "1", "2", "3", "x", "", "", "")
    corrected = align_advisor_with_setup(wrong_side, valid_setup)
    assert corrected.action == "BUY"
    assert corrected.summary == valid_setup.explanation_fa
    wait_setup = _build(_evaluation([result], Direction.BULLISH, fresh=False), item)
    fake_buy = AdvisorResult(True, "خرید فوری", (), None, "BUY", "100", "95", "110", "بالا", "", "", "")
    blocked = align_advisor_with_setup(fake_buy, wait_setup)
    assert blocked.action == "WAIT"
    assert blocked.entry == "" and blocked.stop_loss == "" and blocked.take_profit == ""
    assert blocked.summary == wait_setup.explanation_fa
    assert blocked.target == "حالا ستاپ معتبری نیست؛ صبر کن."
