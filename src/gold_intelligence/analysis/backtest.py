"""Walk-forward, out-of-sample evaluation of analytical scenarios.

This module simulates hypothetical fills against supplied closed candles; it
never sends or modifies orders. Positive spread, slippage and commission
assumptions are explicit. Position sizing and R-multiples are hypothetical
price-unit calculations, not account or broker return evidence.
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
from .indicators import calculate_ema
from .multi_timeframe import MultiTimeframeConfig, analyze_multi_timeframe
from .multi_timeframe_models import Direction
from .scenarios import (
    MarketScenario, ScenarioConfig, ScenarioKind, ScenarioStatus, generate_scenarios,
)


_ALL_TIMEFRAMES = (Timeframe.D1, Timeframe.H4, Timeframe.H1, Timeframe.M30,
                   Timeframe.M15, Timeframe.M5, Timeframe.M1)
_REGIME_ORDER = ("TRENDING_UP", "TRENDING_DOWN", "RANGE", "UNKNOWN")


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
    slippage_price_units: float = 0.0
    commission_per_unit_per_side: float = 0.0
    account_equity: float = 10000.0
    risk_per_trade_fraction: float = 0.01

    def __post_init__(self) -> None:
        if self.out_of_sample_start.tzinfo is None:
            raise ValueError("out_of_sample_start must be timezone-aware")
        if not math.isfinite(self.spread_price_units) or self.spread_price_units <= 0:
            raise ValueError("an explicit positive spread_price_units assumption is required")
        if not math.isfinite(self.transaction_cost_per_unit_per_side) or self.transaction_cost_per_unit_per_side < 0:
            raise ValueError("transaction cost must be finite and non-negative")
        if not math.isfinite(self.slippage_price_units) or self.slippage_price_units < 0:
            raise ValueError("slippage_price_units must be finite and non-negative")
        if not math.isfinite(self.commission_per_unit_per_side) or self.commission_per_unit_per_side < 0:
            raise ValueError("commission_per_unit_per_side must be finite and non-negative")
        if not math.isfinite(self.account_equity) or self.account_equity <= 0:
            raise ValueError("account_equity must be finite and positive")
        if (not math.isfinite(self.risk_per_trade_fraction)
                or not 0 < self.risk_per_trade_fraction <= 1):
            raise ValueError("risk_per_trade_fraction must be finite and between zero and one")
        if min(self.entry_wait_bars, self.max_holding_bars, self.minimum_sample_trades) < 1:
            raise ValueError("entry wait, holding horizon, and minimum sample must be positive")
        if not self.decision_timeframes or len(set(self.decision_timeframes)) != len(self.decision_timeframes):
            raise ValueError("decision_timeframes must be non-empty and unique")
        if any(tf not in self.analysis_config.timeframes for tf in self.decision_timeframes):
            raise ValueError("every decision timeframe must be included in analysis_config.timeframes")

    @property
    def total_commission_per_unit_per_side(self) -> float:
        """Commission per unit per side. ``transaction_cost_per_unit_per_side`` is retained."""
        return self.transaction_cost_per_unit_per_side + self.commission_per_unit_per_side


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
    by_regime = metrics_by_regime(all_trades)
    truncated_exits = sum(1 for trade in all_trades if trade.exit_reason == "evaluation_end")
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
    if truncated_exits:
        warnings.append(
            f"{truncated_exits} hypothetical trade(s) reached the data/window end before the maximum "
            "holding period and were marked evaluation_end at the final close."
        )
    assumptions = (
        f"OHLC bars are treated as BID-based; configured fixed spread {config.spread_price_units:g} price units "
        "is added to buy-side fills (long entry, short exit); long exits and short entries use BID.",
        f"Slippage assumption {config.slippage_price_units:g} price units is applied adversely to every entry and exit fill.",
        f"Commission is {config.total_commission_per_unit_per_side:g} price units per unit per side "
        f"(transaction_cost_per_unit_per_side={config.transaction_cost_per_unit_per_side:g}, "
        f"commission_per_unit_per_side={config.commission_per_unit_per_side:g}); gross P&L uses simulated fills "
        "before commission, net P&L subtracts commission, and spread/slippage costs are reported separately.",
        f"Position size is hypothetical: account equity {config.account_equity:g} is held fixed (not compounded), risk per trade "
        f"{config.risk_per_trade_fraction * 100:.4g}% of equity divided by planned risk per unit; fractional units "
        "are allowed and no leverage, margin, lot-size or broker execution rules are modeled.",
        "Entry uses the conservative source-derived zone/level boundary; no fill is assumed if price never trades into the entry reference within entry_wait_bars. Planned risk per unit includes adverse spread/slippage and round-trip commission; a stop-out at the reference level therefore approximates -1R before gaps.",
        "If stop/invalidation and target are both touched in one OHLC candle, stop/invalidation is conservatively assumed first; a target-only touch on the entry candle is ignored because intrabar order is unknowable.",
        "If neither stop nor target is touched within max_holding_bars, the trade exits at the final bar close and is marked maximum_holding_period; if available data ends first, it is marked evaluation_end at the final available close.",
        "Market regime is classified causally with EMA20/EMA50 of closed decision-timeframe candles at the signal close: TRENDING_UP, TRENDING_DOWN, RANGE, or UNKNOWN.",
        "Scenario rules are fixed; no parameter fitting or optimization is performed on the evaluation period.",
        "Each decision timeframe is evaluated independently; trades across different timeframes may overlap and are not a combined portfolio.",
    )
    development_start = min(development_times) if development_times else None
    return BacktestReport(
        symbol, cutoff, oos_start, development_start, config.decision_timeframes,
        config.spread_price_units, config.transaction_cost_per_unit_per_side,
        signals_evaluated, skipped, tuple(all_trades), overall, longs, shorts,
        by_timeframe, tuple(warnings), assumptions,
        slippage_price_units=config.slippage_price_units,
        commission_per_unit_per_side=config.commission_per_unit_per_side,
        account_equity=config.account_equity,
        risk_per_trade_fraction=config.risk_per_trade_fraction,
        by_regime=by_regime,
        truncated_exits=truncated_exits,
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
    regimes = classify_market_regime(stream)
    for index, signal_candle in enumerate(stream):
        decision_time = _close_time(signal_candle)
        if decision_time < oos_start:
            continue
        signals += 1
        if index <= last_exit_index:
            skipped += 1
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
        trade = replace(trade, regime=regimes[index])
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
    """Simulate one directional scenario with consistent bid/ask fills.

    OHLC is BID-based. Long enters at ASK (bid boundary + spread + slippage) and
    exits at BID (bid level or gap price - slippage). Short enters at BID (bid
    boundary - slippage) and exits at ASK (bid level or gap price + spread +
    slippage). Spread is therefore paid once per round trip on the buy side and
    slippage is adverse on every fill. Stop/invalidation is checked before target
    on every bar, including the entry bar; target is ignored on the entry bar.
    """
    entry_ref = scenario.entry_reference
    stop_ref = scenario.stop_loss_reference
    target_ref = scenario.target_references[0] if scenario.target_references else None
    if entry_ref is None or stop_ref is None or target_ref is None or scenario.risk_reward is None:
        return None
    direction = scenario.direction
    if direction not in (Direction.BULLISH, Direction.BEARISH):
        return None
    bullish = direction is Direction.BULLISH
    final_index = len(candles) - 1
    if signal_index >= final_index:
        return None
    entry_index = None
    entry_search_end = min(final_index, signal_index + config.entry_wait_bars)
    for candidate_index in range(signal_index + 1, entry_search_end + 1):
        candle = candles[candidate_index]
        if candle.low <= entry_ref.high and candle.high >= entry_ref.low:
            entry_index = candidate_index
            break
    if entry_index is None:
        return None

    entry_bar = candles[entry_index]
    spread = config.spread_price_units
    slippage = config.slippage_price_units
    commission_per_unit = 2.0 * config.total_commission_per_unit_per_side
    if bullish:
        entry_fill = entry_ref.high + spread + slippage
        stop_level = stop_ref.high
        target_level = target_ref.low
        stop_exit_expected = stop_level - slippage
        stop_distance_per_unit = entry_fill - stop_exit_expected
    else:
        entry_fill = entry_ref.low - slippage
        stop_level = stop_ref.low
        target_level = target_ref.high
        stop_exit_expected = stop_level + spread + slippage
        stop_distance_per_unit = stop_exit_expected - entry_fill
    # Risk per unit includes adverse spread/slippage and round-trip commission so a
    # stop-out at the reference level loses approximately one risk unit.
    planned_risk_per_unit = stop_distance_per_unit + commission_per_unit
    if not math.isfinite(planned_risk_per_unit) or planned_risk_per_unit <= 0:
        return None

    last_index = min(final_index, entry_index + config.max_holding_bars - 1)
    exit_price: float | None = None
    exit_reason = "maximum_holding_period"
    exit_index = last_index
    for i in range(entry_index, last_index + 1):
        candle = candles[i]
        if bullish:
            stop_hit = candle.low <= stop_level
            target_hit = candle.high >= target_level
            if stop_hit:
                exit_bid = min(stop_level, candle.open)
                exit_price = exit_bid - slippage
                exit_reason, exit_index = "stop_loss", i
                break
            if i == entry_index:
                continue
            if target_hit:
                exit_price = target_level - slippage
                exit_reason, exit_index = "take_profit", i
                break
        else:
            stop_hit = candle.high >= stop_level
            target_hit = candle.low <= target_level
            if stop_hit:
                exit_bid = max(stop_level, candle.open)
                exit_price = exit_bid + spread + slippage
                exit_reason, exit_index = "stop_loss", i
                break
            if i == entry_index:
                continue
            if target_hit:
                exit_price = target_level + spread + slippage
                exit_reason, exit_index = "take_profit", i
                break
    if exit_price is None:
        final_bar = candles[last_index]
        if bullish:
            exit_price = final_bar.close - slippage
        else:
            exit_price = final_bar.close + spread + slippage
        exit_index = last_index
        if last_index >= entry_index + config.max_holding_bars - 1:
            exit_reason = "maximum_holding_period"
        else:
            exit_reason = "evaluation_end"

    gross_pnl = (exit_price - entry_fill) if bullish else (entry_fill - exit_price)
    commission = commission_per_unit
    net_pnl = gross_pnl - commission
    risk_amount = config.account_equity * config.risk_per_trade_fraction
    position_units = risk_amount / planned_risk_per_unit
    r_multiple = net_pnl / planned_risk_per_unit
    outcome = (SimulatedOutcome.BREAKEVEN if abs(net_pnl) < 1e-12 else
               SimulatedOutcome.WIN if net_pnl > 0 else SimulatedOutcome.LOSS)
    evidence = scenario.supporting_evidence_ids + scenario.conflicting_evidence_ids
    trade = HypotheticalTrade(
        scenario.kind, scenario.decision_timeframe, scenario.analysis_timestamp,
        entry_bar.timestamp, candles[exit_index].timestamp, entry_fill, exit_price,
        stop_level, target_level, net_pnl, scenario.risk_reward,
        exit_index - entry_index + 1, outcome, exit_reason, evidence,
        "Hypothetical fill; spread/slippage in fills, net after commission; not a real order.",
        gross_pnl_price_units=gross_pnl,
        commission_price_units=commission,
        spread_cost_price_units=spread,
        slippage_cost_price_units=2.0 * slippage,
        planned_risk_per_unit=planned_risk_per_unit,
        position_units=position_units,
        risk_amount_account=risk_amount,
        gross_pnl_account=gross_pnl * position_units,
        net_pnl_account=net_pnl * position_units,
        r_multiple=r_multiple,
    )
    return trade, exit_index


def classify_market_regime(candles: Sequence[Candle]) -> tuple[str, ...]:
    """Causal regime label per closed decision-timeframe candle.

    Uses only EMA20/EMA50 values aligned with each candle; values that are
    unavailable during warm-up are labeled UNKNOWN.
    """
    if not candles:
        return ()
    fast = calculate_ema(candles, 20).values
    slow = calculate_ema(candles, 50).values
    regimes: list[str] = []
    for index, candle in enumerate(candles):
        fast_value = fast[index]
        slow_value = slow[index]
        if fast_value is None or slow_value is None:
            regimes.append("UNKNOWN")
        elif candle.close > slow_value and fast_value > slow_value:
            regimes.append("TRENDING_UP")
        elif candle.close < slow_value and fast_value < slow_value:
            regimes.append("TRENDING_DOWN")
        else:
            regimes.append("RANGE")
    return tuple(regimes)


def metrics_by_regime(trades: Sequence[HypotheticalTrade]) -> tuple[tuple[str, PerformanceMetrics], ...]:
    groups: list[tuple[str, PerformanceMetrics]] = []
    for regime in _REGIME_ORDER:
        subset = [trade for trade in trades if trade.regime == regime]
        if subset:
            groups.append((regime, _metrics(subset)))
    return tuple(groups)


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
    planned_risks = [t.planned_risk_per_unit for t in trades if t.planned_risk_per_unit > 0]
    position_units = [t.position_units for t in trades if t.position_units > 0]
    r_values = [t.r_multiple for t in trades if t.r_multiple is not None]
    return PerformanceMetrics(
        count, wins, losses, breakeven, wins / count if count else None,
        profit_factor, expectancy, drawdown, planned_rr, consecutive,
        sum(t.net_pnl_price_units for t in trades),
        gross_pnl_price_units=sum(t.gross_pnl_price_units for t in trades),
        total_commission_price_units=sum(t.commission_price_units for t in trades),
        total_spread_cost_price_units=sum(t.spread_cost_price_units for t in trades),
        total_slippage_cost_price_units=sum(t.slippage_cost_price_units for t in trades),
        gross_pnl_account=sum(t.gross_pnl_account for t in trades),
        net_pnl_account=sum(t.net_pnl_account for t in trades),
        average_planned_risk_per_unit=sum(planned_risks) / len(planned_risks) if planned_risks else None,
        average_position_units=sum(position_units) / len(position_units) if position_units else None,
        average_r_multiple=sum(r_values) / len(r_values) if r_values else None,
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
