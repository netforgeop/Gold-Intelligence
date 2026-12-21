"""Synchronous analysis adapter, intended to be called only by a worker."""
from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
import math
from typing import Mapping, Sequence

from gold_intelligence.analysis.backtest import BacktestConfig, walk_forward_validate
from gold_intelligence.analysis.backtest_models import BacktestReport
from gold_intelligence.analysis.indicators import calculate_ema
from gold_intelligence.analysis.multi_timeframe import MultiTimeframeConfig, analyze_multi_timeframe
from gold_intelligence.analysis.multi_timeframe_models import Availability, MultiTimeframeReport
from gold_intelligence.analysis.scenarios import MarketScenario, ScenarioConfig, generate_scenarios
from gold_intelligence.analysis.strategies import StrategyConfig, StrategyEvaluation, evaluate_strategies
from gold_intelligence.analysis.trade_setup import TradeSetup, TradeSetupConfig, build_trade_setup
from gold_intelligence.market_data.models import Candle, Timeframe

DEFAULT_BACKTEST_OOS_BARS = 120


@dataclass(frozen=True, slots=True)
class DashboardAnalysis:
    report: MultiTimeframeReport
    scenarios: tuple[MarketScenario, ...]
    calculated_at: datetime
    decision_timeframe: Timeframe = Timeframe.M15
    ema_series: tuple[tuple[str, tuple[tuple[datetime, float], ...]], ...] = ()
    backtest: BacktestReport | None = None
    backtest_note: str | None = None
    backtest_spread_price_units: float | None = None
    strategy_evaluation: StrategyEvaluation | None = None
    trade_setup: TradeSetup | None = None


def analyze_dashboard_snapshot(
    candles_by_timeframe: Mapping[Timeframe, Sequence[Candle]], *,
    symbol: str,
    as_of: datetime | None = None,
    analysis_config: MultiTimeframeConfig = MultiTimeframeConfig(),
    scenario_config: ScenarioConfig = ScenarioConfig(),
    spread_price_units: float | None = None,
    include_backtest: bool = True,
    max_oos_bars: int = DEFAULT_BACKTEST_OOS_BARS,
    strategy_config: StrategyConfig | None = None,
    trade_config: TradeSetupConfig | None = None,
    bid: float | None = None,
    ask: float | None = None,
) -> DashboardAnalysis:
    """Calculate a point-in-time snapshot. Caller must provide broker candles."""
    cut = as_of or datetime.now(timezone.utc)
    report = analyze_multi_timeframe(candles_by_timeframe, symbol=symbol, as_of=cut, config=analysis_config)
    scenarios = generate_scenarios(report, config=scenario_config)
    decision_tf = scenario_config.decision_timeframe
    ema_series = _build_ema_series(
        candles_by_timeframe.get(decision_tf) or (), decision_tf, report,
        analysis_config,
    )
    strategy_evaluation = evaluate_strategies(
        report, candles_by_timeframe, decision_tf, as_of=cut,
        analysis_config=analysis_config, strategy_config=strategy_config,
    )
    trade_setup = build_trade_setup(
        report, strategy_evaluation, candles_by_timeframe, decision_tf, as_of=cut,
        symbol=symbol, bid=bid, ask=ask, spread=spread_price_units, config=trade_config,
    )
    snapshot = DashboardAnalysis(
        report, scenarios, datetime.now(timezone.utc), decision_tf, ema_series,
        strategy_evaluation=strategy_evaluation, trade_setup=trade_setup,
    )
    if include_backtest:
        backtest, note = run_dashboard_backtest(
            candles_by_timeframe, symbol=symbol, as_of=cut,
            scenario_config=scenario_config, spread_price_units=spread_price_units,
            max_oos_bars=max_oos_bars,
        )
        snapshot = replace(
            snapshot, backtest=backtest, backtest_note=note,
            backtest_spread_price_units=spread_price_units,
        )
    return snapshot


def _build_ema_series(
    candles: Sequence[Candle], timeframe: Timeframe, report: MultiTimeframeReport,
    analysis_config: MultiTimeframeConfig,
) -> tuple[tuple[str, tuple[tuple[datetime, float], ...]], ...]:
    """Build source-aligned EMA overlay points from the existing indicator module."""
    if timeframe not in report.expected_timeframes:
        return ()
    analysis = report.for_timeframe(timeframe)
    if analysis.availability in (Availability.MISSING, Availability.INVALID, Availability.INSUFFICIENT):
        return ()
    closed = [
        candle for candle in candles
        if isinstance(candle, Candle)
        and candle.timestamp + timedelta(seconds=timeframe.seconds) <= report.as_of
    ]
    if not closed:
        return ()
    series: list[tuple[str, tuple[tuple[datetime, float], ...]]] = []
    try:
        for period in analysis_config.ema_periods:
            values = calculate_ema(closed, period)
            points = tuple(
                (candle.timestamp, float(value))
                for candle, value in zip(closed, values.values)
                if value is not None
            )
            series.append((f"EMA{period}", points))
    except (TypeError, ValueError):
        return ()
    return tuple(series)


def run_dashboard_backtest(
    candles_by_timeframe: Mapping[Timeframe, Sequence[Candle]], *,
    symbol: str,
    as_of: datetime,
    scenario_config: ScenarioConfig = ScenarioConfig(),
    spread_price_units: float | None = None,
    max_oos_bars: int = DEFAULT_BACKTEST_OOS_BARS,
    minimum_sample_trades: int = 30,
    commission_per_unit_per_side: float = 0.0,
    slippage_price_units: float = 0.0,
    account_equity: float = 10000.0,
    risk_per_trade_fraction: float = 0.01,
) -> tuple[BacktestReport | None, str | None]:
    """Run chronological walk-forward validation for the selected decision timeframe.

    The dashboard backtest uses only broker candles for that decision timeframe
    (no cross-timeframe substitution) and the existing backtesting module.
    A fixed out-of-sample window of at most ``max_oos_bars`` closed bars is scored.
    """
    if as_of.tzinfo is None:
        raise ValueError("as_of must be timezone-aware")
    if (
        spread_price_units is None
        or not math.isfinite(spread_price_units)
        or spread_price_units <= 0
    ):
        return None, "Backtest unavailable: an explicit positive broker spread assumption is required."
    if max_oos_bars < 1:
        return None, "Backtest unavailable: out-of-sample bar count must be positive."
    timeframe = scenario_config.decision_timeframe
    cutoff = as_of.astimezone(timezone.utc)
    stream = candles_by_timeframe.get(timeframe) or ()
    closed = [
        candle for candle in stream
        if isinstance(candle, Candle)
        and candle.timestamp + timedelta(seconds=timeframe.seconds) <= cutoff
    ]
    if not closed:
        return None, f"Backtest unavailable: no closed broker candles for {timeframe.value}."
    if len(closed) < 2:
        return None, f"Backtest unavailable: insufficient closed history for {timeframe.value}."
    oos_index = max(0, len(closed) - max_oos_bars)
    oos_start = closed[oos_index].timestamp + timedelta(seconds=timeframe.seconds)
    analysis_config = MultiTimeframeConfig(timeframes=(timeframe,))
    try:
        config = BacktestConfig(
            out_of_sample_start=oos_start,
            spread_price_units=float(spread_price_units),
            decision_timeframes=(timeframe,),
            minimum_sample_trades=minimum_sample_trades,
            analysis_config=analysis_config,
            scenario_config=replace(scenario_config, decision_timeframe=timeframe),
            commission_per_unit_per_side=commission_per_unit_per_side,
            slippage_price_units=slippage_price_units,
            account_equity=account_equity,
            risk_per_trade_fraction=risk_per_trade_fraction,
        )
        report = walk_forward_validate({timeframe: closed}, symbol=symbol, as_of=cutoff, config=config)
    except (TypeError, ValueError) as exc:
        return None, f"Backtest unavailable: {exc}"
    return report, None
