"""Walk-forward, out-of-sample evaluation of analytical scenarios.

This module simulates hypothetical fills against supplied candles; it never
sends or modifies orders. A fixed spread assumption must be explicitly set.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
import math
from typing import Mapping, Sequence

from gold_intelligence.market_data.models import Candle, Timeframe
from .backtest_models import (
    BacktestReport, HypotheticalTrade, PerformanceMetrics, SimulatedOutcome,
)
from .multi_timeframe import MultiTimeframeConfig, analyze_multi_timeframe
from .multi_timeframe_models import Direction
from .scenarios import (
    MarketScenario, ScenarioConfig, ScenarioKind, ScenarioStatus, generate_scenarios,
)


_ALL_TIMEFRAMES = (Timeframe.D1, Timeframe.H4, Timeframe.H1, Timeframe.M30,
                   Timeframe.M15, Timeframe.M5, Timeframe.M1)


@dataclass(frozen=True, slots=True)
class BacktestConfig:
    out_of_sample_start: datetime
    spread_price_units: float
    decision_timeframes: tuple[Timeframe, ...] = _ALL_TIMEFRAMES
    transaction_cost_per_unit_per_side: float = 0.0
    entry_wait_bars: int = 5
    max_holding_bars: int = 20
    minimum_sample_trades: int = 30
    analysis_config: MultiTimeframeConfig = MultiTimeframeConfig()
    scenario_config: ScenarioConfig = ScenarioConfig()

    def __post_init__(self) -> None:
        if self.out_of_sample_start.tzinfo is None:
            raise ValueError("out_of_sample_start must be timezone-aware")
        if not math.isfinite(self.spread_price_units) or self.spread_price_units <= 0:
            raise ValueError("an explicit positive spread_price_units assumption is required")
        if not math.isfinite(self.transaction_cost_per_unit_per_side) or self.transaction_cost_per_unit_per_side < 0:
            raise ValueError("transaction cost must be finite and non-negative")
        if min(self.entry_wait_bars, self.max_holding_bars, self.minimum_sample_trades) < 1:
            raise ValueError("entry wait, holding horizon, and minimum sample must be positive")
        if not self.decision_timeframes or len(set(self.decision_timeframes)) != len(self.decision_timeframes):
            raise ValueError("decision_timeframes must be non-empty and unique")
        if any(tf not in self.analysis_config.timeframes for tf in self.decision_timeframes):
            raise ValueError("every decision timeframe must be included in analysis_config.timeframes")


def walk_forward_validate(
    candles_by_timeframe: Mapping[Timeframe, Sequence[Candle]],
    *,
    symbol: str,
    as_of: datetime,
    config: BacktestConfig,
) -> BacktestReport:
    """Evaluate triggered scenarios after a fixed development/OOS split.

    At each decision close the Stage E as-of filter builds a causal report and
    Stage F scenarios. Signals before out_of_sample_start are development-only;
    those bars may warm indicators but never count as evaluation trades. Each
    timeframe is simulated independently, so cross-timeframe trades can overlap.
    """
    if as_of.tzinfo is None:
        raise ValueError("as_of must be timezone-aware")
    cutoff = as_of.astimezone(timezone.utc)
    oos_start = config.out_of_sample_start.astimezone(timezone.utc)
    if oos_start > cutoff:
        raise ValueError("out_of_sample_start cannot be later than as_of")
    all_trades: list[HypotheticalTrade] = []
    signals_evaluated = 0
    skipped = 0
    development_times: list[datetime] = []
    missing_timeframes: list[Timeframe] = []
    for stream in candles_by_timeframe.values():
        development_times.extend(candle.timestamp for candle in stream if candle.timestamp < oos_start)

    for timeframe in config.decision_timeframes:
        stream = candles_by_timeframe.get(timeframe)
        if not stream:
            missing_timeframes.append(timeframe)
            continue
        _validate_source(stream, symbol, timeframe)
        closed = [c for c in stream if _close_time(c) <= cutoff]
        if not closed:
            missing_timeframes.append(timeframe)
            continue
        tf_trades, tf_signals, tf_skipped = _evaluate_timeframe(
            candles_by_timeframe, stream=closed, timeframe=timeframe, symbol=symbol,
            cutoff=cutoff, oos_start=oos_start, config=config,
        )
        all_trades.extend(tf_trades)
        signals_evaluated += tf_signals
        skipped += tf_skipped

    all_trades.sort(key=lambda trade: (trade.exit_timestamp, trade.entry_timestamp, trade.timeframe.value))
    overall = _metrics(all_trades)
    longs = _metrics([trade for trade in all_trades if trade.scenario is ScenarioKind.BULLISH])
    shorts = _metrics([trade for trade in all_trades if trade.scenario is ScenarioKind.BEARISH])
    by_timeframe = tuple((timeframe, _metrics([t for t in all_trades if t.timeframe is timeframe]))
                         for timeframe in config.decision_timeframes)
    warnings: list[str] = []
    if missing_timeframes:
        warnings.append("No closed evaluation candles were available for: " + ", ".join(tf.value for tf in missing_timeframes) + ".")
    if overall.total_trades < config.minimum_sample_trades:
        warnings.append(f"Insufficient out-of-sample sample: {overall.total_trades} trades; "
                        f"configured minimum is {config.minimum_sample_trades}.")
    if not all_trades:
        warnings.append("No eligible triggered scenarios produced a simulated fill and completed outcome.")
    if overall.total_trades and not any(t.net_pnl_price_units < 0 for t in all_trades):
        warnings.append("Profit factor is undefined because the sample has no losing trades.")
    assumptions = (
        f"OHLC is treated as BID-based; configured fixed spread {config.spread_price_units:g} price units is added to ask-side fills.",
        f"Transaction cost is {config.transaction_cost_per_unit_per_side:g} price units per unit per side; simulated position size is one unit.",
        "Entry uses the conservative source-derived zone boundary; no slippage model is applied.",
        "If stop and target are both touched in one OHLC candle, stop is conservatively assumed first; a target-only touch on the entry candle is ignored because intrabar order is unknowable.",
        "Scenario rules are fixed; no parameter fitting or optimization is performed on the evaluation period.",
        "Each decision timeframe is evaluated independently; trades across different timeframes may overlap.",
    )
    development_start = min(development_times) if development_times else None
    return BacktestReport(
        symbol, cutoff, oos_start, development_start, config.decision_timeframes,
        config.spread_price_units, config.transaction_cost_per_unit_per_side,
        signals_evaluated, skipped, tuple(all_trades), overall, longs, shorts,
        by_timeframe, tuple(warnings), assumptions,
    )


def _evaluate_timeframe(
    candles_by_timeframe: Mapping[Timeframe, Sequence[Candle]], *,
    stream: Sequence[Candle], timeframe: Timeframe, symbol: str,
    cutoff: datetime, oos_start: datetime, config: BacktestConfig,
) -> tuple[list[HypotheticalTrade], int, int]:
    signals = skipped = 0
    trades: list[HypotheticalTrade] = []
    last_exit_index = -1
    scenario_config = replace(config.scenario_config, decision_timeframe=timeframe)
    for index, signal_candle in enumerate(stream):
        decision_time = _close_time(signal_candle)
        if decision_time < oos_start:
            continue
        signals += 1
        if index <= last_exit_index:
            continue
        report = analyze_multi_timeframe(
            candles_by_timeframe, symbol=symbol, as_of=decision_time,
            config=config.analysis_config,
        )
        scenarios = generate_scenarios(report, config=scenario_config)
        triggered = [s for s in scenarios if s.kind in (ScenarioKind.BULLISH, ScenarioKind.BEARISH)
                     and s.status is ScenarioStatus.TRIGGERED]
        if len(triggered) != 1:
            if len(triggered) > 1:
                skipped += 1
            continue
        scenario = triggered[0]
        if (scenario.entry_reference is None or scenario.stop_loss_reference is None
                or not scenario.target_references or scenario.risk_reward is None):
            skipped += 1
            continue
        result = _simulate_scenario(scenario, stream, signal_index=index, config=config)
        if result is None:
            skipped += 1
            continue
        trade, exit_index = result
        trades.append(trade)
        last_exit_index = exit_index
    return trades, signals, skipped


def _simulate_scenario(
    scenario: MarketScenario,
    candles: Sequence[Candle],
    *,
    signal_index: int,
    config: BacktestConfig,
) -> tuple[HypotheticalTrade, int] | None:
    entry_ref = scenario.entry_reference
    stop_ref = scenario.stop_loss_reference
    target_ref = scenario.target_references[0] if scenario.target_references else None
    if entry_ref is None or stop_ref is None or target_ref is None or scenario.risk_reward is None:
        return None
    direction = scenario.direction
    final_index = len(candles) - 1
    entry_index = None
    for candidate_index in range(signal_index + 1, min(final_index, signal_index + config.entry_wait_bars) + 1):
        candle = candles[candidate_index]
        if candle.low <= entry_ref.high and candle.high >= entry_ref.low:
            entry_index = candidate_index
            break
    if entry_index is None:
        return None

    entry_bar = candles[entry_index]
    # Conservative boundary fills; source OHLC is treated as BID, so a long
    # crosses the configured spread at entry and a short crosses it at exit.
    if direction is Direction.BULLISH:
        entry_fill = entry_ref.high + config.spread_price_units
        stop_price = stop_ref.high
        target_price = target_ref.low
    else:
        entry_fill = entry_ref.low
        stop_price = stop_ref.low
        target_price = target_ref.high

    last_index = min(final_index, entry_index + config.max_holding_bars - 1)
    exit_price: float | None = None
    exit_reason = "maximum_holding_period"
    exit_index = last_index
    outcome = SimulatedOutcome.BREAKEVEN
    for i in range(entry_index, last_index + 1):
        candle = candles[i]
        if direction is Direction.BULLISH:
            stop_hit = candle.low <= stop_price
            target_hit = candle.high >= target_price
            if stop_hit:
                exit_price = min(stop_price, candle.open)
                exit_reason, exit_index = "stop_loss", i
                break
            # OHLC cannot tell whether a target was reached before or after an
            # entry fill within the same bar. Ignore same-bar target exits.
            if i == entry_index:
                continue
            if target_hit:
                exit_price = target_price
                exit_reason, exit_index = "take_profit", i
                break
        else:
            stop_ask = stop_price
            target_ask = target_price + config.spread_price_units
            stop_hit = candle.high + config.spread_price_units >= stop_ask
            target_hit = candle.low + config.spread_price_units <= target_ask
            if stop_hit:
                exit_price = max(stop_ask, candle.open + config.spread_price_units)
                exit_reason, exit_index = "stop_loss", i
                break
            if i == entry_index:
                continue
            if target_hit:
                exit_price = target_ask
                exit_reason, exit_index = "take_profit", i
                break
    if exit_price is None:
        final_bar = candles[last_index]
        exit_price = final_bar.close if direction is Direction.BULLISH else final_bar.close + config.spread_price_units
    transaction_cost = 2.0 * config.transaction_cost_per_unit_per_side
    gross_pnl = (exit_price - entry_fill) if direction is Direction.BULLISH else (entry_fill - exit_price)
    net_pnl = gross_pnl - transaction_cost
    outcome = (SimulatedOutcome.BREAKEVEN if abs(net_pnl) < 1e-12 else
               SimulatedOutcome.WIN if net_pnl > 0 else SimulatedOutcome.LOSS)
    evidence = scenario.supporting_evidence_ids + scenario.conflicting_evidence_ids
    trade = HypotheticalTrade(
        scenario.kind, scenario.decision_timeframe, scenario.analysis_timestamp,
        entry_bar.timestamp, candles[exit_index].timestamp, entry_fill, exit_price,
        stop_price, target_price, net_pnl, scenario.risk_reward,
        exit_index - entry_index + 1, outcome, exit_reason, evidence,
        "Hypothetical OHLC fill under explicit spread/cost assumptions; not a real order.",
    )
    return trade, exit_index


def _metrics(trades: Sequence[HypotheticalTrade]) -> PerformanceMetrics:
    count = len(trades)
    wins = sum(t.outcome is SimulatedOutcome.WIN for t in trades)
    losses = sum(t.outcome is SimulatedOutcome.LOSS for t in trades)
    breakeven = sum(t.outcome is SimulatedOutcome.BREAKEVEN for t in trades)
    gross_profit = sum(t.net_pnl_price_units for t in trades if t.net_pnl_price_units > 0)
    gross_loss = -sum(t.net_pnl_price_units for t in trades if t.net_pnl_price_units < 0)
    expectancy = sum(t.net_pnl_price_units for t in trades) / count if count else None
    profit_factor = gross_profit / gross_loss if gross_loss > 0 else None
    planned_rr = sum(t.planned_risk_reward for t in trades) / count if count else None
    equity = peak = drawdown = 0.0
    consecutive = current_consecutive = 0
    for trade in trades:
        equity += trade.net_pnl_price_units
        peak = max(peak, equity)
        drawdown = max(drawdown, peak - equity)
        if trade.outcome is SimulatedOutcome.LOSS:
            current_consecutive += 1
            consecutive = max(consecutive, current_consecutive)
        else:
            current_consecutive = 0
    return PerformanceMetrics(
        count, wins, losses, breakeven, wins / count if count else None,
        profit_factor, expectancy, drawdown, planned_rr, consecutive,
        sum(t.net_pnl_price_units for t in trades),
    )


def _validate_source(candles: Sequence[Candle], symbol: str, timeframe: Timeframe) -> None:
    previous: Candle | None = None
    for candle in candles:
        if not isinstance(candle, Candle):
            raise TypeError("backtest requires normalized Candle inputs")
        if candle.symbol != symbol or candle.timeframe is not timeframe:
            raise ValueError("backtest decision stream symbol/timeframe mismatch")
        if previous is not None:
            if candle.provider != previous.provider:
                raise ValueError("backtest stream mixes providers")
            if candle.timestamp <= previous.timestamp:
                raise ValueError("backtest candles must be strictly chronological")
        previous = candle


def _close_time(candle: Candle) -> datetime:
    return candle.timestamp + timedelta(seconds=candle.timeframe.seconds)
