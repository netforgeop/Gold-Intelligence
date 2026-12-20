from datetime import datetime, timedelta, timezone

import pytest

from gold_intelligence.analysis.backtest import (
    BacktestConfig, _metrics, _simulate_scenario, walk_forward_validate,
)
from gold_intelligence.analysis.backtest_models import HypotheticalTrade, SimulatedOutcome
from gold_intelligence.analysis.multi_timeframe import MultiTimeframeConfig
from gold_intelligence.analysis.multi_timeframe_models import Direction
from gold_intelligence.analysis.scenarios import (
    MarketScenario, PriceReference, ScenarioConfig, ScenarioKind, ScenarioStatus,
)
from gold_intelligence.market_data.models import Candle, Timeframe


START = datetime(2025, 1, 1, tzinfo=timezone.utc)


def make_bars(closes, highs=None, lows=None):
    highs = highs or [price + 1 for price in closes]
    lows = lows or [price - 1 for price in closes]
    return [Candle("XAUUSD", Timeframe.M1, START + timedelta(minutes=i), price,
                   highs[i], lows[i], price, 10, provider="synthetic")
            for i, price in enumerate(closes)]


def scenario():
    return MarketScenario(
        kind=ScenarioKind.BULLISH, status=ScenarioStatus.TRIGGERED,
        direction=Direction.BULLISH,
        analysis_timestamp=START + timedelta(minutes=2), decision_timeframe=Timeframe.M1,
        rationale="test",
        entry_conditions="touch source level", entry_reference=PriceReference(
            "SUPPORT_ENTRY", Timeframe.M1, 99, 100, START, START, "source support"),
        invalidation_conditions="close below source stop", stop_loss_reference=PriceReference(
            "LOWER_SWING_STOP", Timeframe.M1, 95, 95, START, START, "source swing"),
        target_references=(PriceReference("RESISTANCE_TARGET", Timeframe.M1, 110, 110, START, START, "source resistance"),),
        risk_reward=2.5, expiration_conditions="expire", supporting_evidence_ids=("e1",),
        conflicting_evidence_ids=(), failure_reasons=(),
    )


def test_simulation_applies_fixed_spread_and_transaction_cost():
    bars = make_bars([101, 101, 102, 110], highs=[102, 102, 103, 111],
                     lows=[100, 100, 99.5, 102])
    config = BacktestConfig(START, spread_price_units=0.5, transaction_cost_per_unit_per_side=0.1,
                            decision_timeframes=(Timeframe.M1,),
                            analysis_config=MultiTimeframeConfig(timeframes=(Timeframe.M1,)),
                            scenario_config=ScenarioConfig(Timeframe.M1))
    trade, exit_index = _simulate_scenario(scenario(), bars, signal_index=1, config=config)
    assert exit_index == 3
    assert trade.entry_price == pytest.approx(100.5)
    assert trade.exit_price == pytest.approx(110)
    assert trade.net_pnl_price_units == pytest.approx(9.3)
    assert trade.outcome is SimulatedOutcome.WIN
    assert trade.exit_reason == "take_profit"


def test_same_bar_stop_and_target_uses_conservative_stop_first():
    bars = make_bars([101, 101, 101], highs=[102, 102, 112], lows=[100, 100, 94])
    config = BacktestConfig(START, spread_price_units=0.5,
                            decision_timeframes=(Timeframe.M1,),
                            analysis_config=MultiTimeframeConfig(timeframes=(Timeframe.M1,)),
                            scenario_config=ScenarioConfig(Timeframe.M1))
    trade, exit_index = _simulate_scenario(scenario(), bars, signal_index=1, config=config)
    assert exit_index == 2
    assert trade.exit_reason == "stop_loss"
    assert trade.outcome is SimulatedOutcome.LOSS
    assert trade.net_pnl_price_units < 0


def test_entry_bar_target_only_is_not_assumed_to_happen_after_entry():
    bars = make_bars([101, 101, 101, 103], highs=[102, 102, 112, 104],
                     lows=[100, 100, 99.5, 102])
    config = BacktestConfig(START, spread_price_units=0.5, max_holding_bars=1,
                            decision_timeframes=(Timeframe.M1,),
                            analysis_config=MultiTimeframeConfig(timeframes=(Timeframe.M1,)),
                            scenario_config=ScenarioConfig(Timeframe.M1))
    trade, exit_index = _simulate_scenario(scenario(), bars, signal_index=1, config=config)
    assert exit_index == 2
    assert trade.exit_reason == "maximum_holding_period"


def test_walk_forward_is_oos_only_and_future_append_does_not_change_report():
    data = make_bars([100 + i * 0.1 for i in range(30)])
    cutoff = data[-1].timestamp + timedelta(minutes=1)
    oos = data[-5].timestamp + timedelta(minutes=1)
    config = BacktestConfig(oos, spread_price_units=0.4,
                            decision_timeframes=(Timeframe.M1,),
                            analysis_config=MultiTimeframeConfig(timeframes=(Timeframe.M1,)),
                            scenario_config=ScenarioConfig(Timeframe.M1))
    first = walk_forward_validate({Timeframe.M1: data}, symbol="XAUUSD", as_of=cutoff, config=config)
    future_bar = Candle("XAUUSD", Timeframe.M1, cutoff, 10000, 10001, 9999, 10000, 1, provider="synthetic")
    second = walk_forward_validate({Timeframe.M1: data + [future_bar]}, symbol="XAUUSD", as_of=cutoff, config=config)
    assert first == second
    assert first.signals_evaluated == 5
    assert first.overall.total_trades == 0
    assert any("Insufficient out-of-sample sample" in warning for warning in first.warnings)


def test_metrics_report_required_statistics_and_loss_streaks():
    base = scenario()
    trades = [
        HypotheticalTrade(ScenarioKind.BEARISH, Timeframe.M1, START, START + timedelta(minutes=2), START + timedelta(minutes=3),
                          100, 103, 105, 90, -3, 1.5, 2, SimulatedOutcome.LOSS, "stop_loss", (), "test"),
        HypotheticalTrade(ScenarioKind.BEARISH, Timeframe.M1, START, START + timedelta(minutes=6), START + timedelta(minutes=7),
                          100, 102, 105, 90, -2, 1.1, 2, SimulatedOutcome.LOSS, "stop_loss", (), "test"),
        HypotheticalTrade(ScenarioKind.BULLISH, Timeframe.M1, START, START, START + timedelta(minutes=1),
                          100, 105, 95, 110, 5, 2.0, 2, SimulatedOutcome.WIN, "take_profit", (), "test"),
        HypotheticalTrade(ScenarioKind.BULLISH, Timeframe.M1, START, START + timedelta(minutes=4), START + timedelta(minutes=5),
                          100, 100, 95, 110, 0, 1.2, 2, SimulatedOutcome.BREAKEVEN, "maximum_holding_period", (), "test"),
    ]
    metrics = _metrics(trades)
    assert metrics.total_trades == 4
    assert metrics.win_rate == pytest.approx(0.25)
    assert metrics.profit_factor == pytest.approx(5 / 5)
    assert metrics.expectancy_price_units == pytest.approx(0.0)
    assert metrics.maximum_drawdown_price_units == pytest.approx(5.0)
    assert metrics.average_planned_risk_reward == pytest.approx(1.45)
    assert metrics.maximum_consecutive_losses == 2


def test_explicit_spread_and_oos_time_are_required():
    with pytest.raises(ValueError, match="spread_price_units"):
        BacktestConfig(START, spread_price_units=0)
    with pytest.raises(ValueError, match="timezone-aware"):
        BacktestConfig(datetime(2025, 1, 1), spread_price_units=0.2)
