from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest

from gold_intelligence.analysis import validation as validation_module
from gold_intelligence.analysis.backtest import (
    BacktestConfig, _metrics, _simulate_scenario, classify_market_regime,
    metrics_by_regime, walk_forward_validate,
)
from gold_intelligence.analysis.backtest_models import HypotheticalTrade, SimulatedOutcome
from gold_intelligence.analysis.multi_timeframe import MultiTimeframeConfig
from gold_intelligence.analysis.multi_timeframe_models import Direction
from gold_intelligence.analysis.scenarios import (
    MarketScenario, PriceReference, ScenarioConfig, ScenarioKind, ScenarioStatus,
)
from gold_intelligence.analysis.validation import (
    WalkForwardConfig, evaluate_timeframe_windows, sensitivity_analysis,
    walk_forward_windows,
)
from gold_intelligence.market_data.models import Candle, Timeframe

START = datetime(2025, 1, 1, tzinfo=timezone.utc)


def make_bars(closes, highs=None, lows=None, opens=None):
    highs = highs or [price + 1 for price in closes]
    lows = lows or [price - 1 for price in closes]
    opens = opens or closes
    return [Candle("XAUUSD", Timeframe.M1, START + timedelta(minutes=i), opens[i],
                   highs[i], lows[i], closes[i], 10, provider="synthetic")
            for i, price in enumerate(closes)]


def base_config(**overrides):
    values = dict(
        out_of_sample_start=START, spread_price_units=0.5,
        decision_timeframes=(Timeframe.M1,),
        analysis_config=MultiTimeframeConfig(timeframes=(Timeframe.M1,)),
        scenario_config=ScenarioConfig(Timeframe.M1),
    )
    values.update(overrides)
    return BacktestConfig(**values)


def scenario(direction=Direction.BULLISH):
    if direction is Direction.BULLISH:
        entry = PriceReference("SUPPORT_ENTRY", Timeframe.M1, 99, 100, START, START, "source support")
        stop = PriceReference("LOWER_SWING_STOP", Timeframe.M1, 94, 95, START, START, "source stop")
        target = PriceReference("RESISTANCE_TARGET", Timeframe.M1, 110, 111, START, START, "source target")
        kind = ScenarioKind.BULLISH
    else:
        entry = PriceReference("RESISTANCE_ENTRY", Timeframe.M1, 100, 101, START, START, "source resistance")
        stop = PriceReference("UPPER_SWING_STOP", Timeframe.M1, 104, 105, START, START, "source stop")
        target = PriceReference("SUPPORT_TARGET", Timeframe.M1, 89, 90, START, START, "source target")
        kind = ScenarioKind.BEARISH
    return MarketScenario(
        kind=kind, status=ScenarioStatus.TRIGGERED, direction=direction,
        analysis_timestamp=START + timedelta(minutes=2), decision_timeframe=Timeframe.M1,
        rationale="test", entry_conditions="touch source level", entry_reference=entry,
        invalidation_conditions="touch source stop", stop_loss_reference=stop,
        target_references=(target,), risk_reward=2.5, expiration_conditions="expire",
        supporting_evidence_ids=("e1",), conflicting_evidence_ids=(), failure_reasons=(),
    )


def test_long_slippage_commission_sizing_and_gross_net_distinction():
    bars = make_bars([101, 101, 102, 110], highs=[102, 102, 103, 111],
                     lows=[100, 100, 99.5, 102])
    config = base_config(spread_price_units=0.5, slippage_price_units=0.1,
                         commission_per_unit_per_side=0.2, account_equity=10000.0,
                         risk_per_trade_fraction=0.02)
    trade, exit_index = _simulate_scenario(scenario(), bars, signal_index=1, config=config)
    expected_entry = 100 + 0.5 + 0.1
    expected_exit = 110 - 0.1
    expected_gross = expected_exit - expected_entry
    expected_commission = 2 * 0.2
    expected_net = expected_gross - expected_commission
    expected_risk = expected_entry - (95 - 0.1) + expected_commission
    expected_units = 200.0 / expected_risk
    assert exit_index == 3
    assert trade.exit_reason == "take_profit"
    assert trade.entry_price == pytest.approx(expected_entry)
    assert trade.exit_price == pytest.approx(expected_exit)
    assert trade.gross_pnl_price_units == pytest.approx(expected_gross)
    assert trade.commission_price_units == pytest.approx(expected_commission)
    assert trade.net_pnl_price_units == pytest.approx(expected_net)
    assert trade.spread_cost_price_units == pytest.approx(0.5)
    assert trade.slippage_cost_price_units == pytest.approx(0.2)
    assert trade.planned_risk_per_unit == pytest.approx(expected_risk)
    assert trade.position_units == pytest.approx(expected_units)
    assert trade.risk_amount_account == pytest.approx(200.0)
    assert trade.gross_pnl_account == pytest.approx(expected_gross * expected_units)
    assert trade.net_pnl_account == pytest.approx(expected_net * expected_units)
    assert trade.r_multiple == pytest.approx(expected_net / expected_risk)
    metrics = _metrics([trade])
    assert metrics.gross_pnl_price_units == pytest.approx(expected_gross)
    assert metrics.total_commission_price_units == pytest.approx(expected_commission)
    assert metrics.net_pnl_price_units == pytest.approx(expected_net)
    assert metrics.average_r_multiple == pytest.approx(expected_net / expected_risk)
    assert metrics.average_position_units == pytest.approx(expected_units)
    assert metrics.average_planned_risk_per_unit == pytest.approx(expected_risk)
    assert metrics.net_pnl_account == pytest.approx(expected_net * expected_units)


def test_short_spread_and_slippage_are_paid_on_entry_and_ask_exit():
    bars = make_bars([101, 101, 101, 88], highs=[102, 102, 102, 90],
                     lows=[100, 100, 99, 87])
    config = base_config(spread_price_units=0.5, slippage_price_units=0.1,
                         commission_per_unit_per_side=0.2)
    trade, exit_index = _simulate_scenario(scenario(Direction.BEARISH), bars,
                                           signal_index=1, config=config)
    expected_entry = 100 - 0.1
    expected_exit = 90 + 0.5 + 0.1
    expected_gross = expected_entry - expected_exit
    expected_net = expected_gross - 0.4
    expected_risk = 104 + 0.5 + 0.1 - expected_entry + 0.4
    assert exit_index == 3
    assert trade.exit_reason == "take_profit"
    assert trade.entry_price == pytest.approx(expected_entry)
    assert trade.exit_price == pytest.approx(expected_exit)
    assert trade.gross_pnl_price_units == pytest.approx(expected_gross)
    assert trade.net_pnl_price_units == pytest.approx(expected_net)
    assert trade.planned_risk_per_unit == pytest.approx(expected_risk)
    assert trade.r_multiple == pytest.approx(expected_net / expected_risk)
    assert trade.spread_cost_price_units == pytest.approx(0.5)
    assert trade.slippage_cost_price_units == pytest.approx(0.2)


def test_short_stop_and_target_same_candle_uses_stop_first():
    bars = make_bars([101, 101, 101, 103], highs=[102, 102, 102, 105],
                     lows=[100, 100, 99, 88])
    config = base_config(spread_price_units=0.5, slippage_price_units=0.1,
                         commission_per_unit_per_side=0.1)
    trade, exit_index = _simulate_scenario(scenario(Direction.BEARISH), bars,
                                           signal_index=1, config=config)
    assert exit_index == 3
    assert trade.exit_reason == "stop_loss"
    assert trade.outcome is SimulatedOutcome.LOSS
    assert trade.entry_price == pytest.approx(99.9)
    assert trade.exit_price == pytest.approx(104 + 0.5 + 0.1)
    assert trade.net_pnl_price_units < 0
    expected_risk = 104 + 0.5 + 0.1 - 99.9 + 0.2
    assert trade.planned_risk_per_unit == pytest.approx(expected_risk)
    assert trade.r_multiple == pytest.approx(trade.net_pnl_price_units / expected_risk)


def test_data_end_before_holding_horizon_is_marked_evaluation_end():
    bars = make_bars([101, 101, 101, 101], highs=[102, 102, 102, 102],
                     lows=[100, 100, 99.5, 100], opens=[101, 101, 101, 101])
    config = base_config(spread_price_units=0.5, max_holding_bars=20)
    trade, exit_index = _simulate_scenario(scenario(), bars, signal_index=1, config=config)
    assert exit_index == 3
    assert trade.exit_reason == "evaluation_end"
    # Final bar close is 101, so long exit at BID = 101; entry = 100.5.
    assert trade.exit_price == pytest.approx(101)
    assert trade.holding_bars == 2


def test_cost_and_risk_config_assumptions_are_validated():
    with pytest.raises(ValueError, match="slippage_price_units"):
        base_config(slippage_price_units=-0.1)
    with pytest.raises(ValueError, match="commission_per_unit_per_side"):
        base_config(commission_per_unit_per_side=-0.1)
    with pytest.raises(ValueError, match="account_equity"):
        base_config(account_equity=0)
    with pytest.raises(ValueError, match="risk_per_trade_fraction"):
        base_config(risk_per_trade_fraction=0)
    with pytest.raises(ValueError, match="risk_per_trade_fraction"):
        base_config(risk_per_trade_fraction=1.5)


def test_metrics_by_regime_groups_trades():
    bars = make_bars([101, 101, 102, 110], highs=[102, 102, 103, 111],
                     lows=[100, 100, 99.5, 102])
    config = base_config()
    trade, _ = _simulate_scenario(scenario(), bars, signal_index=1, config=config)
    up = replace(trade, regime="TRENDING_UP")
    range_trade = replace(trade, regime="RANGE")
    grouped = dict(metrics_by_regime([up, range_trade]))
    assert set(grouped) == {"TRENDING_UP", "RANGE"}
    assert grouped["TRENDING_UP"].total_trades == 1
    assert grouped["RANGE"].total_trades == 1
    assert "UNKNOWN" not in grouped


def test_rsi_and_atr_are_also_causal_when_future_candles_are_appended():
    from gold_intelligence.analysis.indicators import calculate_atr, calculate_rsi
    data = make_bars([100 + (i % 5) * 0.3 - (2 if i % 7 == 0 else 0) for i in range(60)])
    future_bars = make_bars([1, 500, 1], highs=[501, 502, 2], lows=[0.5, 0.5, 0.5])
    future_bars = [replace(c, timestamp=data[-1].timestamp + timedelta(minutes=i + 1))
                   for i, c in enumerate(future_bars)]
    for function, period in ((calculate_rsi, 14), (calculate_atr, 14)):
        prefix = function(data, period).values
        full = function(data + future_bars, period).values
        assert full[:len(data)] == pytest.approx(prefix)


def test_market_regime_is_causal_and_does_not_change_with_future_bars():
    closes = [100 + i * 0.2 for i in range(60)]
    data = make_bars(closes)
    first = classify_market_regime(data)
    assert first[:49] == ("UNKNOWN",) * 49
    assert first[-1] == "TRENDING_UP"
    future = Candle("XAUUSD", Timeframe.M1, START + timedelta(minutes=60),
                    1, 2, 0.5, 1, 1, provider="synthetic")
    second = classify_market_regime(data + [future])
    assert second[:60] == first


def _window_data(count=80):
    start = START
    out = []
    price = 2000.0
    for i in range(count):
        cycle = i % 16
        if cycle < 8:
            close = price + (0.1 if i % 2 else -0.1)
        elif cycle < 11:
            close = price + 0.8
        else:
            close = price - 0.4
        open_ = price
        high = max(open_, close) + 0.2
        low = min(open_, close) - 0.2
        price = close
        if price > 2010:
            price = 2002
        out.append(Candle("XAUUSD", Timeframe.M1, start + timedelta(minutes=i),
                          open_, high, low, close, 10, provider="synthetic"))
    return out


def _walk_config(**overrides):
    values = dict(
        spread_price_units=0.2,
        decision_timeframes=(Timeframe.M1,),
        oos_windows=3, warmup_bars=20, in_sample_fraction=0.2,
        analysis_config=MultiTimeframeConfig(timeframes=(Timeframe.M1,)),
        scenario_config=ScenarioConfig(Timeframe.M1),
        minimum_sample_trades=30,
    )
    values.update(overrides)
    return WalkForwardConfig(**values)


def test_walk_forward_windows_are_chronological_disjoint_is_then_oos():
    data = _window_data(80)
    as_of = data[-1].timestamp + timedelta(minutes=1)
    result = evaluate_timeframe_windows(
        {Timeframe.M1: data}, symbol="XAUUSD", as_of=as_of,
        timeframe=Timeframe.M1, config=_walk_config(),
    )
    assert result.in_sample_window is not None
    assert result.in_sample_window.label == "IN_SAMPLE"
    assert result.in_sample_window.window_index == 0
    assert len(result.oos_windows) == 3
    assert [w.window_index for w in result.oos_windows] == [1, 2, 3]
    assert all(w.label == "OUT_OF_SAMPLE" for w in result.oos_windows)
    windows = [result.in_sample_window, *result.oos_windows]
    # 80 bars, 20 warm-up -> 60; 20% IS = 12; remaining 48 / 3 = 16 each.
    expected_bars = [12, 16, 16, 16]
    for window, bars in zip(windows, expected_bars):
        assert window.report.out_of_sample_start == window.start
        assert window.report.as_of == window.end
        assert window.report.signals_evaluated == bars
        assert window.start <= window.end
        assert window.report.development_start is not None
        assert window.report.development_start < window.start
        for trade in window.report.trades:
            assert window.start <= trade.signal_timestamp <= window.end
    for earlier, later in zip(windows, windows[1:]):
        assert earlier.end < later.start
        assert later.start == earlier.end + timedelta(minutes=1)
    assert result.oos_metrics is not None
    assert result.oos_metrics.total_trades == sum(len(w.report.trades) for w in result.oos_windows)
    assert any("Insufficient out-of-sample sample" in w for w in result.warnings)
    assert any("Fixed scenario" in a for a in result.assumptions)


def test_walk_forward_windows_ignore_future_candles_beyond_as_of():
    data = _window_data(80)
    as_of = data[-1].timestamp + timedelta(minutes=1)
    future = Candle("XAUUSD", Timeframe.M1, as_of, 9999, 10000, 9998, 9999, 1,
                    provider="synthetic")
    config = _walk_config()
    first = evaluate_timeframe_windows(
        {Timeframe.M1: data}, symbol="XAUUSD", as_of=as_of,
        timeframe=Timeframe.M1, config=config,
    )
    second = evaluate_timeframe_windows(
        {Timeframe.M1: data + [future]}, symbol="XAUUSD", as_of=as_of,
        timeframe=Timeframe.M1, config=config,
    )
    assert first == second


def test_walk_forward_insufficient_history_and_reduced_windows_are_explicit():
    data = _window_data(15)
    as_of = data[-1].timestamp + timedelta(minutes=1)
    empty = evaluate_timeframe_windows(
        {Timeframe.M1: data}, symbol="XAUUSD", as_of=as_of,
        timeframe=Timeframe.M1, config=_walk_config(warmup_bars=20),
    )
    assert empty.in_sample_window is None
    assert empty.oos_windows == ()
    assert empty.oos_metrics is None
    assert any("Insufficient closed history" in warning for warning in empty.warnings)

    short = _window_data(23)
    as_of_short = short[-1].timestamp + timedelta(minutes=1)
    reduced = evaluate_timeframe_windows(
        {Timeframe.M1: short}, symbol="XAUUSD", as_of=as_of_short,
        timeframe=Timeframe.M1, config=_walk_config(warmup_bars=20, in_sample_fraction=0.6, oos_windows=3),
    )
    assert reduced.in_sample_window is not None
    assert len(reduced.oos_windows) == 2
    assert all(window.report.signals_evaluated == 1 for window in reduced.oos_windows)
    assert any("Requested 3 out-of-sample windows" in warning for warning in reduced.warnings)


def test_walk_forward_windows_group_results_by_timeframe():
    m1 = _window_data(50)
    step = Timeframe.M5.seconds
    m5 = [Candle("XAUUSD", Timeframe.M5, START + timedelta(seconds=step * i),
                 c.open, c.high, c.low, c.close, 10, provider="synthetic")
          for i, c in enumerate(_window_data(50))]
    as_of = m5[-1].timestamp + timedelta(seconds=step)
    config = _walk_config(
        decision_timeframes=(Timeframe.M1, Timeframe.M5),
        analysis_config=MultiTimeframeConfig(timeframes=(Timeframe.M1, Timeframe.M5)),
    )
    results = walk_forward_windows({Timeframe.M1: m1, Timeframe.M5: m5},
                                   symbol="XAUUSD", as_of=as_of, config=config)
    assert [r.timeframe for r in results] == [Timeframe.M1, Timeframe.M5]
    for result in results:
        assert result.in_sample_window is not None
        assert result.in_sample_window.report.evaluation_timeframes == (result.timeframe,)
        assert all(w.report.evaluation_timeframes == (result.timeframe,)
                   for w in result.oos_windows)


def test_walk_forward_config_rejects_invalid_boundaries_and_assumptions():
    with pytest.raises(ValueError, match="in_sample_fraction"):
        _walk_config(in_sample_fraction=1.0)
    with pytest.raises(ValueError, match="spread_price_units"):
        _walk_config(spread_price_units=0)
    with pytest.raises(ValueError, match="decision timeframe"):
        _walk_config(decision_timeframes=(Timeframe.M5,))


def test_sensitivity_analysis_varies_one_cost_at_a_time_without_optimization(monkeypatch):
    data = _window_data(30)
    as_of = data[-1].timestamp + timedelta(minutes=1)
    base = base_config(
        out_of_sample_start=data[-5].timestamp + timedelta(minutes=1),
        spread_price_units=0.2, slippage_price_units=0.0,
        commission_per_unit_per_side=0.0, minimum_sample_trades=30,
    )
    calls = []
    real_validate = validation_module.walk_forward_validate

    def spy(candles_by_timeframe, *, symbol, as_of, config):
        calls.append(config)
        return real_validate(candles_by_timeframe, symbol=symbol, as_of=as_of, config=config)

    monkeypatch.setattr(validation_module, "walk_forward_validate", spy)
    points = sensitivity_analysis(
        {Timeframe.M1: data}, symbol="XAUUSD", as_of=as_of, config=base,
        spread_values=(0.1, 0.4), slippage_values=(0.0, 0.15),
        commission_values=(0.0, 0.05),
    )
    assert [p.label for p in points] == [
        "base", "spread=0.1", "spread=0.4", "slippage=0", "slippage=0.15",
        "commission=0", "commission=0.05",
    ]
    assert len(calls) == 7
    # Every point keeps the same OOS boundary and only changes its named cost.
    for call in calls:
        assert call.out_of_sample_start == base.out_of_sample_start
        assert call.spread_price_units > 0
    spread_point = next(p for p in points if p.label == "spread=0.4")
    assert spread_point.spread_price_units == pytest.approx(0.4)
    assert spread_point.slippage_price_units == pytest.approx(0.0)
    assert spread_point.commission_per_unit_per_side == pytest.approx(0.0)
    slip_point = next(p for p in points if p.label == "slippage=0.15")
    assert slip_point.spread_price_units == pytest.approx(0.2)
    assert slip_point.slippage_price_units == pytest.approx(0.15)
    commission_point = next(p for p in points if p.label == "commission=0.05")
    assert commission_point.spread_price_units == pytest.approx(0.2)
    assert commission_point.slippage_price_units == pytest.approx(0.0)
    assert commission_point.commission_per_unit_per_side == pytest.approx(0.05)


def test_sensitivity_analysis_rejects_invalid_cost_inputs():
    data = _window_data(30)
    as_of = data[-1].timestamp + timedelta(minutes=1)
    base = base_config(out_of_sample_start=data[-5].timestamp + timedelta(minutes=1))
    with pytest.raises(ValueError, match="spread_price_units"):
        sensitivity_analysis({Timeframe.M1: data}, symbol="XAUUSD", as_of=as_of,
                             config=base, spread_values=(0.0,))
    with pytest.raises(ValueError, match="slippage_price_units"):
        sensitivity_analysis({Timeframe.M1: data}, symbol="XAUUSD", as_of=as_of,
                             config=base, slippage_values=(-0.1,))
    with pytest.raises(ValueError, match="commission_per_unit_per_side"):
        sensitivity_analysis({Timeframe.M1: data}, symbol="XAUUSD", as_of=as_of,
                             config=base, commission_values=(-0.1,))


def test_dashboard_backtest_adapter_passes_cost_and_risk_assumptions():
    from gold_intelligence.analysis.dashboard_service import run_dashboard_backtest
    data = _window_data(320)
    cut = data[-1].timestamp + timedelta(minutes=1)
    report, note = run_dashboard_backtest(
        {Timeframe.M1: data}, symbol="XAUUSD", as_of=cut,
        scenario_config=ScenarioConfig(Timeframe.M1), spread_price_units=0.2,
        commission_per_unit_per_side=0.05, slippage_price_units=0.02,
        account_equity=5000.0, risk_per_trade_fraction=0.005,
    )
    assert note is None and report is not None
    assert report.spread_price_units == pytest.approx(0.2)
    assert report.commission_per_unit_per_side == pytest.approx(0.05)
    assert report.slippage_price_units == pytest.approx(0.02)
    assert report.account_equity == pytest.approx(5000.0)
    assert report.risk_per_trade_fraction == pytest.approx(0.005)
    assert any("gross P&L" in assumption for assumption in report.assumptions)
    assert any("Position size is hypothetical" in assumption for assumption in report.assumptions)
