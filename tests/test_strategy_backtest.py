"""Tests for chronological strategy backtesting, robustness and comparisons."""
from datetime import datetime, timedelta, timezone
import time

from gold_intelligence.analysis.strategy_backtest import (
    StrategyBacktestConfig, StrategyTrade, _metrics, backtest_strategy_setups,
    compare_with_scenario_engine, parameter_sensitivity,
)
from gold_intelligence.analysis.trade_setup import TradeSetupConfig
from gold_intelligence.market_data.models import Timeframe
from gold_intelligence.analysis.strategies import StrategyConfig

from test_dashboard_ui import synthetic_candles

TF = Timeframe.M15


def _config(**overrides):
    base = dict(
        spread_price_units=0.2, slippage_price_units=0.02, commission_per_unit_per_side=0.01,
        oos_fraction=0.3, min_oos_trades=5, warmup_bars=90, max_eval_bars=35,
        max_hold_bars=10, pending_expiry_bars=3,
        trade_config=TradeSetupConfig(spread_fallback_price_units=0.2),
        strategy_config=StrategyConfig(),
    )
    base.update(overrides)
    return StrategyBacktestConfig(**base)


def _run(candles, **overrides):
    return backtest_strategy_setups(candles, symbol="XAUUSD", timeframe=TF, config=_config(**overrides))


def test_backtest_is_deterministic_and_has_valid_trade_timeline():
    candles = synthetic_candles(TF, 165)
    first = _run(candles)
    second = _run(candles)
    assert first.trades == second.trades
    assert first.overall == second.overall
    assert first.assumptions and any("masked" in item for item in first.assumptions)
    assert first.overall.trades == len(first.trades)
    assert first.overall.trades >= 0
    assert first.overall.max_consecutive_losses >= 0
    assert first.overall.max_drawdown_r >= 0
    if first.overall.trades < 5:
        assert any("Out-of-sample sample size" in warning for warning in first.warnings)
    for trade in first.trades:
        assert trade.entry_time > trade.signal_time
        assert trade.exit_time >= trade.entry_time
        assert trade.direction in {"BUY", "SELL"}
        assert trade.entry_type in {"MARKET", "PENDING"}
        assert trade.outcome in {"WIN", "LOSS", "EXPIRED"}
        if trade.direction == "BUY":
            assert trade.stop_price < trade.entry_price < trade.target_price
        else:
            assert trade.stop_price > trade.entry_price > trade.target_price
        if trade.outcome == "WIN":
            assert trade.r_multiple > 0
        if trade.outcome == "LOSS":
            assert trade.r_multiple < 0
        assert trade.segment in {"IN_SAMPLE", "OUT_OF_SAMPLE"}
        assert trade.strategies


def test_future_candles_are_masked_by_as_of():
    full = synthetic_candles(TF, 220)
    cut_index = 165
    cutoff = full[cut_index - 1].timestamp + timedelta(seconds=TF.seconds)
    with_future = backtest_strategy_setups(full, symbol="XAUUSD", timeframe=TF, as_of=cutoff, config=_config())
    truncated = backtest_strategy_setups(full[:cut_index], symbol="XAUUSD", timeframe=TF, config=_config())
    assert [trade.signal_time for trade in with_future.trades] == [
        trade.signal_time for trade in truncated.trades]
    assert [trade.r_multiple for trade in with_future.trades] == [
        trade.r_multiple for trade in truncated.trades]
    assert all(trade.signal_time < cutoff for trade in with_future.trades)


def test_metrics_drawdown_losses_profit_factor_and_expectancy():
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    def trade(index, outcome, r):
        return StrategyTrade(
            signal_index=index, signal_time=start + timedelta(minutes=15 * index), direction="BUY",
            entry_type="MARKET", entry_time=start + timedelta(minutes=15 * (index + 1)),
            entry_price=100.0, stop_price=99.0, target_price=102.0,
            exit_time=start + timedelta(minutes=15 * (index + 2)), exit_price=100.0,
            outcome=outcome, r_multiple=r, net_pnl_price_units=r, bars_held=1,
            strategies=("supply_demand",), regime="TREND_UP", segment="OUT_OF_SAMPLE",
        )
    trades = [trade(0, "WIN", 2.0), trade(1, "LOSS", -1.0), trade(2, "LOSS", -1.0),
              trade(3, "LOSS", -1.0), trade(4, "WIN", 1.5), trade(5, "EXPIRED", 0.0)]
    metrics = _metrics(trades, 50)
    assert metrics.trades == 6 and metrics.wins == 2 and metrics.losses == 3 and metrics.expired == 1
    assert metrics.win_rate == round(2 / 6, 4)
    assert metrics.profit_factor == round(3.5 / 3.0, 3)
    assert metrics.expectancy_r == round(0.5 / 6, 4)
    assert metrics.max_consecutive_losses == 3
    # peak 2 -> equity -1 gives 3R drawdown
    assert metrics.max_drawdown_r == 3.0
    assert metrics.trade_frequency_per_100_bars == 12.0
    empty = _metrics((), 10)
    assert empty.win_rate is None and empty.expectancy_r is None and empty.profit_factor is None


def test_parameter_sensitivity_runs_requested_grid_without_fitting():
    candles = synthetic_candles(TF, 150)
    grid = ((1.2, 0.7), (2.5, 0.7))
    started = time.monotonic()
    rows = parameter_sensitivity(candles, symbol="XAUUSD", timeframe=TF,
                                 base_config=_config(max_eval_bars=18), grid=grid)
    elapsed = time.monotonic() - started
    assert len(rows) == 2
    assert [(row.min_risk_reward, row.min_stop_atr) for row in rows] == list(grid)
    assert all(row.trades == row.overall.trades for row in rows)
    assert elapsed < 60


def test_comparison_with_scenario_engine_returns_both_hypothetical_reports():
    candles = synthetic_candles(TF, 150)
    result = compare_with_scenario_engine(candles, symbol="XAUUSD", timeframe=TF,
                                          config=_config(max_eval_bars=18))
    assert set(result) == {"strategy_report", "baseline_report", "baseline_note", "note"}
    assert result["strategy_report"].assumptions
    assert "hypothetical" in result["note"].lower()
    baseline = result["baseline_report"]
    if baseline is not None:
        assert baseline.evaluated_timeframes if hasattr(baseline, "evaluated_timeframes") else True
        assert baseline.out_of_sample_start <= result["strategy_report"].as_of
    else:
        assert result["baseline_note"]


def test_invalid_config_is_rejected():
    for kwargs in ({"spread_price_units": 0.0}, {"oos_fraction": 1.0}, {"warmup_bars": 5},
                   {"slippage_price_units": -1.0}):
        try:
            StrategyBacktestConfig(**kwargs)
        except ValueError:
            continue
        raise AssertionError(f"expected ValueError for {kwargs}")
