"""Chronological, cost-aware backtesting and robustness checks for strategy setups.

Every decision uses only closed candles up to the signal bar. Entry is simulated on
the next bar (market) or on a later touch of the pending zone. Same-bar ambiguity is
resolved conservatively with stop-first. All results are hypothetical.
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta, timezone
import math
from typing import Sequence

from gold_intelligence.analysis.dashboard_service import analyze_dashboard_snapshot
from gold_intelligence.analysis.multi_timeframe import MultiTimeframeConfig
from gold_intelligence.analysis.scenarios import ScenarioConfig
from gold_intelligence.analysis.strategies import StrategyConfig
from gold_intelligence.analysis.trade_setup import Action, EntryType, TradeSetupConfig
from gold_intelligence.market_data.models import Candle, Timeframe


@dataclass(frozen=True, slots=True)
class StrategyBacktestConfig:
    spread_price_units: float = 0.2
    slippage_price_units: float = 0.0
    commission_per_unit_per_side: float = 0.0
    oos_fraction: float = 0.3
    min_oos_trades: int = 20
    warmup_bars: int = 120
    max_eval_bars: int = 120
    max_hold_bars: int = 20
    pending_expiry_bars: int = 5
    trade_config: TradeSetupConfig = field(default_factory=lambda: TradeSetupConfig(spread_fallback_price_units=0.2))
    strategy_config: StrategyConfig = field(default_factory=StrategyConfig)

    def __post_init__(self) -> None:
        for value in (self.spread_price_units,):
            if not math.isfinite(value) or value <= 0:
                raise ValueError("spread_price_units must be finite and positive")
        for value in (self.slippage_price_units, self.commission_per_unit_per_side):
            if not math.isfinite(value) or value < 0:
                raise ValueError("slippage and commission must be finite and non-negative")
        if not 0.0 < self.oos_fraction < 1.0:
            raise ValueError("oos_fraction must be between zero and one")
        if self.warmup_bars < 30 or self.max_eval_bars < 1 or self.max_hold_bars < 1 or self.pending_expiry_bars < 1:
            raise ValueError("backtest window settings are out of range")


@dataclass(frozen=True, slots=True)
class StrategyTrade:
    signal_index: int
    signal_time: datetime
    direction: str
    entry_type: str
    entry_time: datetime
    entry_price: float
    stop_price: float
    target_price: float
    exit_time: datetime
    exit_price: float
    outcome: str
    r_multiple: float
    net_pnl_price_units: float
    bars_held: int
    strategies: tuple[str, ...]
    regime: str
    segment: str


@dataclass(frozen=True, slots=True)
class StrategyMetrics:
    trades: int
    wins: int
    losses: int
    expired: int
    win_rate: float | None
    profit_factor: float | None
    expectancy_r: float | None
    total_r: float
    max_drawdown_r: float
    max_consecutive_losses: int
    net_pnl_price_units: float
    trade_frequency_per_100_bars: float | None


@dataclass(frozen=True, slots=True)
class StrategyBacktestReport:
    symbol: str
    timeframe: Timeframe
    as_of: datetime
    oos_start: datetime
    evaluation_bars: int
    unfilled_signals: int
    trades: tuple[StrategyTrade, ...]
    overall: StrategyMetrics
    in_sample: StrategyMetrics
    out_of_sample: StrategyMetrics
    warnings: tuple[str, ...]
    assumptions: tuple[str, ...]
    config: StrategyBacktestConfig


@dataclass(frozen=True, slots=True)
class SensitivityRow:
    min_risk_reward: float
    min_stop_atr: float
    overall: StrategyMetrics
    out_of_sample: StrategyMetrics
    trades: int


def _metrics(trades: Sequence[StrategyTrade], evaluation_bars: int) -> StrategyMetrics:
    wins = sum(1 for trade in trades if trade.outcome == "WIN")
    losses = sum(1 for trade in trades if trade.outcome == "LOSS")
    expired = sum(1 for trade in trades if trade.outcome == "EXPIRED")
    gross_profit = sum(trade.r_multiple for trade in trades if trade.r_multiple > 0)
    gross_loss = sum(trade.r_multiple for trade in trades if trade.r_multiple < 0)
    total_r = sum(trade.r_multiple for trade in trades)
    equity = peak = drawdown = 0.0
    streak = worst_streak = 0
    for trade in trades:
        equity += trade.r_multiple
        peak = max(peak, equity)
        drawdown = max(drawdown, peak - equity)
        if trade.outcome == "LOSS":
            streak += 1
            worst_streak = max(worst_streak, streak)
        else:
            streak = 0
    count = len(trades)
    return StrategyMetrics(
        trades=count, wins=wins, losses=losses, expired=expired,
        win_rate=round(wins / count, 4) if count else None,
        profit_factor=round(gross_profit / abs(gross_loss), 3) if gross_loss < 0 else None,
        expectancy_r=round(total_r / count, 4) if count else None,
        total_r=round(total_r, 4), max_drawdown_r=round(drawdown, 4),
        max_consecutive_losses=worst_streak,
        net_pnl_price_units=round(sum(trade.net_pnl_price_units for trade in trades), 4),
        trade_frequency_per_100_bars=round(count / evaluation_bars * 100.0, 2) if evaluation_bars else None,
    )


def _closed_candles(candles: Sequence[Candle], timeframe: Timeframe, as_of: datetime | None) -> list[Candle]:
    cutoff = as_of.astimezone(timezone.utc) if as_of is not None else None
    out = []
    for candle in candles:
        if not isinstance(candle, Candle) or candle.timeframe is not timeframe:
            continue
        if cutoff is not None and candle.timestamp + timedelta(seconds=timeframe.seconds) > cutoff:
            continue
        out.append(candle)
    out.sort(key=lambda item: item.timestamp)
    if len({item.timestamp for item in out}) != len(out):
        raise ValueError("candles must not contain duplicate timestamps")
    return out


def backtest_strategy_setups(
    candles: Sequence[Candle],
    *,
    symbol: str = "XAUUSD",
    timeframe: Timeframe = Timeframe.M15,
    as_of: datetime | None = None,
    config: StrategyBacktestConfig | None = None,
) -> StrategyBacktestReport:
    cfg = config or StrategyBacktestConfig()
    closed = _closed_candles(candles, timeframe, as_of)
    cutoff = (as_of.astimezone(timezone.utc) if as_of is not None
              else (closed[-1].timestamp + timedelta(seconds=timeframe.seconds)
                    if closed else datetime.now(timezone.utc)))
    analysis_config = MultiTimeframeConfig(timeframes=(timeframe,))
    scenario_config = ScenarioConfig(timeframe)
    trade_config = replace(cfg.trade_config, spread_fallback_price_units=cfg.spread_price_units)
    oos_index = int(len(closed) * (1.0 - cfg.oos_fraction))
    oos_start = (closed[oos_index].timestamp if 0 <= oos_index < len(closed) else cutoff)
    start_index = max(cfg.warmup_bars, len(closed) - cfg.max_eval_bars)
    trades: list[StrategyTrade] = []
    unfilled = 0
    warnings: list[str] = []
    evaluation_bars = max(0, (len(closed) - 1) - start_index)
    busy_until = -1
    half_spread = cfg.spread_price_units / 2.0
    if len(closed) < cfg.warmup_bars + 3:
        warnings.append("Insufficient closed candles for strategy backtesting.")
        empty = _metrics((), 0)
        return StrategyBacktestReport(
            symbol, timeframe, cutoff, oos_start, 0, 0, (), empty, empty, empty,
            tuple(warnings), _assumptions(cfg), cfg,
        )
    for index in range(start_index, len(closed) - 1):
        if index <= busy_until:
            continue
        history = closed[max(0, index + 1 - 400): index + 1]
        signal = closed[index]
        close_time = signal.timestamp + timedelta(seconds=timeframe.seconds)
        bid = signal.close - half_spread
        ask = signal.close + half_spread
        snapshot = analyze_dashboard_snapshot(
            {timeframe: history}, symbol=symbol, as_of=close_time, analysis_config=analysis_config,
            scenario_config=scenario_config, spread_price_units=cfg.spread_price_units,
            include_backtest=False, strategy_config=cfg.strategy_config, trade_config=trade_config,
            bid=bid, ask=ask,
        )
        setup = snapshot.trade_setup
        if setup is None or not setup.valid or setup.action not in (Action.BUY, Action.SELL):
            continue
        result = _simulate_setup(
            closed, index, setup, cfg, half_spread,
        )
        if result is None:
            unfilled += 1
            busy_until = max(busy_until, index + cfg.pending_expiry_bars)
            continue
        trade, exit_index = result
        busy_until = exit_index
        trades.append(trade)
    in_sample = tuple(trade for trade in trades if trade.segment == "IN_SAMPLE")
    out_sample = tuple(trade for trade in trades if trade.segment == "OUT_OF_SAMPLE")
    overall_metrics = _metrics(trades, evaluation_bars)
    oos_metrics = _metrics(out_sample, evaluation_bars)
    if not trades:
        warnings.append("No valid strategy setup was produced in this window; WAIT dominated.")
    if len(out_sample) < cfg.min_oos_trades:
        warnings.append(
            f"Out-of-sample sample size is {len(out_sample)} trade(s); at least {cfg.min_oos_trades} "
            "independent trades are required before drawing any performance conclusion."
        )
    warnings.append("Backtest results are hypothetical and use one decision timeframe only; no higher-timeframe filter.")
    return StrategyBacktestReport(
        symbol=symbol, timeframe=timeframe, as_of=cutoff, oos_start=oos_start,
        evaluation_bars=evaluation_bars, unfilled_signals=unfilled, trades=tuple(trades),
        overall=overall_metrics, in_sample=_metrics(in_sample, evaluation_bars),
        out_of_sample=oos_metrics, warnings=tuple(warnings), assumptions=_assumptions(cfg),
        config=cfg,
    )


def _simulate_setup(closed: Sequence[Candle], signal_index: int, setup, cfg: StrategyBacktestConfig,
                    half_spread: float) -> tuple[StrategyTrade, int] | None:
    buy = setup.action is Action.BUY
    slip = cfg.slippage_price_units
    commission = cfg.commission_per_unit_per_side
    stop_price = setup.stop_loss
    target_price = setup.targets[0].price
    entry_index: int | None = None
    entry_price: float | None = None
    adverse = half_spread + slip + commission
    if setup.entry_type is EntryType.MARKET:
        bar = closed[signal_index + 1]
        entry_index = signal_index + 1
        entry_price = bar.open + adverse if buy else bar.open - adverse
    else:
        zone_price = setup.entry_price
        limit_end = min(len(closed) - 1, signal_index + cfg.pending_expiry_bars)
        for candidate_index in range(signal_index + 1, limit_end + 1):
            bar = closed[candidate_index]
            if buy and bar.low <= zone_price:
                fill = min(bar.open, zone_price)
                entry_price = fill + adverse
                entry_index = candidate_index
                break
            if not buy and bar.high >= zone_price:
                fill = max(bar.open, zone_price)
                entry_price = fill - adverse
                entry_index = candidate_index
                break
        if entry_index is None or entry_price is None:
            return None
    if entry_price is None or stop_price is None:
        return None
    if buy and (entry_price <= stop_price or entry_price >= target_price):
        return None
    if not buy and (entry_price >= stop_price or entry_price <= target_price):
        return None
    risk = abs(entry_price - stop_price)
    if risk <= 0:
        return None
    last_bar = None
    exit_index = entry_index
    exit_price: float | None = None
    outcome = "EXPIRED"
    max_index = min(len(closed) - 1, entry_index + cfg.max_hold_bars - 1)
    for candidate_index in range(entry_index, max_index + 1):
        bar = closed[candidate_index]
        last_bar = bar
        exit_index = candidate_index
        if buy:
            if bar.low <= stop_price:
                exit_price = stop_price - adverse
                outcome = "LOSS"
                break
            if bar.high >= target_price:
                exit_price = target_price - adverse
                outcome = "WIN"
                break
        else:
            if bar.high >= stop_price:
                exit_price = stop_price + adverse
                outcome = "LOSS"
                break
            if bar.low <= target_price:
                exit_price = target_price + adverse
                outcome = "WIN"
                break
    if exit_price is None:
        if last_bar is None:
            return None
        exit_price = last_bar.close - adverse if buy else last_bar.close + adverse
        exit_index = max_index
        outcome = "EXPIRED"
    net = (exit_price - entry_price) if buy else (entry_price - exit_price)
    r_multiple = net / risk if risk > 0 else 0.0
    signal = closed[signal_index]
    trade = StrategyTrade(
        signal_index=signal_index, signal_time=signal.timestamp, direction=setup.action.value,
        entry_type=setup.entry_type.value, entry_time=closed[entry_index].timestamp,
        entry_price=round(entry_price, 5), stop_price=round(stop_price, 5),
        target_price=round(target_price, 5), exit_time=closed[exit_index].timestamp,
        exit_price=round(exit_price, 5), outcome=outcome, r_multiple=round(r_multiple, 4),
        net_pnl_price_units=round(net, 4), bars_held=exit_index - entry_index + 1,
        strategies=tuple(setup.supporting_strategies), regime=setup.regime,
        segment="OUT_OF_SAMPLE" if signal.timestamp >= _oos_start_time(closed, cfg) else "IN_SAMPLE",
    )
    return trade, exit_index


def _oos_start_time(closed: Sequence[Candle], cfg: StrategyBacktestConfig) -> datetime:
    index = int(len(closed) * (1.0 - cfg.oos_fraction))
    if 0 <= index < len(closed):
        return closed[index].timestamp
    return closed[-1].timestamp + timedelta(days=1)


def _assumptions(cfg: StrategyBacktestConfig) -> tuple[str, ...]:
    return (
        f"Spread {cfg.spread_price_units:g} price units, slippage {cfg.slippage_price_units:g} "
        f"per side, commission {cfg.commission_per_unit_per_side:g} per unit per side.",
        "Entries use the next bar open (MARKET) or first pending-zone touch; same-bar stop-first conservative handling.",
        "Positions are sequential, risk one unit per trade; R multiple is net PnL divided by initial stop risk.",
        "Only closed candles up to the signal bar are analysed; future candles are masked.",
    )


def parameter_sensitivity(
    candles: Sequence[Candle],
    *,
    symbol: str = "XAUUSD",
    timeframe: Timeframe = Timeframe.M15,
    as_of: datetime | None = None,
    base_config: StrategyBacktestConfig | None = None,
    grid: Sequence[tuple[float, float]] = ((1.2, 0.7), (1.5, 0.7), (2.0, 0.7), (1.5, 1.0)),
) -> tuple[SensitivityRow, ...]:
    """Run the strategy backtest across min-RR and min-stop-ATR values without fitting."""
    base = base_config or StrategyBacktestConfig()
    rows: list[SensitivityRow] = []
    for min_rr, min_stop_atr in grid:
        trade_config = replace(base.trade_config, min_risk_reward=min_rr, min_stop_atr=min_stop_atr,
                               spread_fallback_price_units=base.spread_price_units)
        config = replace(base, trade_config=trade_config)
        report = backtest_strategy_setups(candles, symbol=symbol, timeframe=timeframe, as_of=as_of, config=config)
        rows.append(SensitivityRow(
            min_risk_reward=min_rr, min_stop_atr=min_stop_atr, overall=report.overall,
            out_of_sample=report.out_of_sample, trades=report.overall.trades,
        ))
    return tuple(rows)


def compare_with_scenario_engine(
    candles: Sequence[Candle],
    *,
    symbol: str = "XAUUSD",
    timeframe: Timeframe = Timeframe.M15,
    as_of: datetime | None = None,
    config: StrategyBacktestConfig | None = None,
) -> dict[str, object]:
    """Compare the strategy engine against the existing scenario backtest where both are valid."""
    cfg = config or StrategyBacktestConfig()
    strategy_report = backtest_strategy_setups(candles, symbol=symbol, timeframe=timeframe,
                                               as_of=as_of, config=cfg)
    cutoff = as_of.astimezone(timezone.utc) if as_of is not None else strategy_report.as_of
    closed = _closed_candles(candles, timeframe, cutoff)
    from gold_intelligence.analysis.dashboard_service import run_dashboard_backtest
    baseline, note = run_dashboard_backtest(
        {timeframe: closed}, symbol=symbol, as_of=cutoff, scenario_config=ScenarioConfig(timeframe),
        spread_price_units=cfg.spread_price_units, max_oos_bars=cfg.max_eval_bars,
        commission_per_unit_per_side=cfg.commission_per_unit_per_side,
        slippage_price_units=cfg.slippage_price_units,
    )
    return {
        "strategy_report": strategy_report,
        "baseline_report": baseline,
        "baseline_note": note,
        "note": ("Both engines remain hypothetical. The comparison does not claim profitability; "
                 "sample sizes must be sufficient before any conclusion."),
    }
