"""Chronological multi-window walk-forward evaluation and cost sensitivity.

Rules are fixed. No parameter optimization is performed in this module. Every
window accepts only information available at its own end timestamp, and
in-sample results are kept separate from out-of-sample results.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
import math
from typing import Mapping, Sequence

from gold_intelligence.market_data.models import Candle, Timeframe
from .backtest import (
    BacktestConfig, _close_time, _metrics, _validate_source, metrics_by_regime,
    walk_forward_validate,
)
from .backtest_models import BacktestReport, PerformanceMetrics
from .multi_timeframe import MultiTimeframeConfig
from .scenarios import ScenarioConfig


@dataclass(frozen=True, slots=True)
class WalkForwardConfig:
    spread_price_units: float
    decision_timeframes: tuple[Timeframe, ...] = (Timeframe.M1,)
    transaction_cost_per_unit_per_side: float = 0.0
    commission_per_unit_per_side: float = 0.0
    slippage_price_units: float = 0.0
    account_equity: float = 10000.0
    risk_per_trade_fraction: float = 0.01
    oos_windows: int = 3
    warmup_bars: int = 200
    in_sample_fraction: float = 0.2
    entry_wait_bars: int = 5
    max_holding_bars: int = 20
    minimum_sample_trades: int = 30
    analysis_config: MultiTimeframeConfig = MultiTimeframeConfig()
    scenario_config: ScenarioConfig = ScenarioConfig()

    def __post_init__(self) -> None:
        if not math.isfinite(self.spread_price_units) or self.spread_price_units <= 0:
            raise ValueError("an explicit positive spread_price_units assumption is required")
        if not math.isfinite(self.transaction_cost_per_unit_per_side) or self.transaction_cost_per_unit_per_side < 0:
            raise ValueError("transaction cost must be finite and non-negative")
        if not math.isfinite(self.commission_per_unit_per_side) or self.commission_per_unit_per_side < 0:
            raise ValueError("commission_per_unit_per_side must be finite and non-negative")
        if not math.isfinite(self.slippage_price_units) or self.slippage_price_units < 0:
            raise ValueError("slippage_price_units must be finite and non-negative")
        if not math.isfinite(self.account_equity) or self.account_equity <= 0:
            raise ValueError("account_equity must be finite and positive")
        if not math.isfinite(self.risk_per_trade_fraction) or not 0 < self.risk_per_trade_fraction <= 1:
            raise ValueError("risk_per_trade_fraction must be finite and between zero and one")
        if self.oos_windows < 1 or self.warmup_bars < 1 or self.minimum_sample_trades < 1:
            raise ValueError("oos_windows, warmup_bars and minimum_sample_trades must be positive")
        if not math.isfinite(self.in_sample_fraction) or not 0 < self.in_sample_fraction < 1:
            raise ValueError("in_sample_fraction must be strictly between zero and one")
        if self.entry_wait_bars < 1 or self.max_holding_bars < 1:
            raise ValueError("entry_wait_bars and max_holding_bars must be positive")
        if not self.decision_timeframes or len(set(self.decision_timeframes)) != len(self.decision_timeframes):
            raise ValueError("decision_timeframes must be non-empty and unique")
        if any(tf not in self.analysis_config.timeframes for tf in self.decision_timeframes):
            raise ValueError("every decision timeframe must be included in analysis_config.timeframes")


@dataclass(frozen=True, slots=True)
class EvaluationWindow:
    label: str
    window_index: int
    start: datetime
    end: datetime
    report: BacktestReport


@dataclass(frozen=True, slots=True)
class WalkForwardResult:
    symbol: str
    timeframe: Timeframe
    as_of: datetime
    in_sample_window: EvaluationWindow | None
    oos_windows: tuple[EvaluationWindow, ...]
    oos_metrics: PerformanceMetrics | None
    oos_by_regime: tuple[tuple[str, PerformanceMetrics], ...]
    warnings: tuple[str, ...]
    assumptions: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class SensitivityPoint:
    label: str
    spread_price_units: float
    slippage_price_units: float
    commission_per_unit_per_side: float
    transaction_cost_per_unit_per_side: float
    report: BacktestReport


def evaluate_timeframe_windows(
    candles_by_timeframe: Mapping[Timeframe, Sequence[Candle]], *,
    symbol: str,
    as_of: datetime,
    timeframe: Timeframe,
    config: WalkForwardConfig,
) -> WalkForwardResult:
    """Split one closed decision-timeframe stream into IS and rolling OOS windows.

    After ``warmup_bars`` closed bars used only as context, the next segment is
    evaluated as IN_SAMPLE. The remaining bars are split into contiguous,
    non-overlapping OUT_OF_SAMPLE windows. Each window evaluates only bars whose
    close is inside that window and passes only candles already closed at the
    window end. Earlier bars are context, never scored outside their window.
    """
    if as_of.tzinfo is None:
        raise ValueError("as_of must be timezone-aware")
    if not symbol:
        raise ValueError("symbol must be non-empty")
    cutoff = as_of.astimezone(timezone.utc)
    for key, source in candles_by_timeframe.items():
        if source:
            _validate_source(source, symbol, key)
    stream = candles_by_timeframe.get(timeframe)
    assumptions = (
        "Fixed scenario/structure/level/zone rules; no parameter fitting or optimization is performed on any window.",
        f"Closed candles before the {config.warmup_bars}-bar warm-up are context only and are never scored.",
        "The in-sample segment is reported separately; it is not used to fit parameters.",
        f"The bars after the in-sample segment are split into up to {config.oos_windows} contiguous, non-overlapping out-of-sample windows; each window uses only data closed at its own end.",
        "Prior bars are warm-up/context for later windows. No trade is scored outside its window; a trade still open at a window end exits at that window's final close and is marked evaluation_end.",
        "Each window scores one decision timeframe independently; trades across timeframes may overlap and are not a combined portfolio.",
        f"Spread {config.spread_price_units:g}, slippage {config.slippage_price_units:g}, commission "
        f"{config.commission_per_unit_per_side + config.transaction_cost_per_unit_per_side:g} per unit per side; "
        f"hypothetical account equity {config.account_equity:g}, risk {config.risk_per_trade_fraction * 100:.4g}% per trade.",
        "Market regime is classified causally using EMA20/EMA50 of closed decision candles at the signal close.",
    )
    warnings: list[str] = []
    if not stream:
        warnings.append(f"No candle data was supplied for decision timeframe {timeframe.value}.")
        return _empty_result(symbol, timeframe, cutoff, warnings, assumptions)
    closed = [candle for candle in stream if _close_time(candle) <= cutoff]
    total = len(closed)
    available = total - config.warmup_bars
    if available < 2:
        warnings.append(
            f"Insufficient closed history for walk-forward windows on {timeframe.value}: {total} closed bars, "
            f"{config.warmup_bars} warm-up bars; need at least {config.warmup_bars + 2} closed bars for separate "
            "in-sample and out-of-sample segments."
        )
        return _empty_result(symbol, timeframe, cutoff, warnings, assumptions)
    in_sample_bars = max(1, int(available * config.in_sample_fraction))
    if in_sample_bars >= available:
        in_sample_bars = available - 1
    remaining = available - in_sample_bars
    window_count = min(config.oos_windows, remaining)
    if window_count < config.oos_windows:
        warnings.append(
            f"Requested {config.oos_windows} out-of-sample windows but only {window_count} non-empty window(s) "
            f"fit in {available} post-warm-up bars; no empty window is fabricated."
        )
    base_size, extra = divmod(remaining, window_count)
    sizes = [base_size + (1 if index < extra else 0) for index in range(window_count)]
    in_sample_start_index = config.warmup_bars
    in_sample_end_index = in_sample_start_index + in_sample_bars - 1
    in_sample_window = _evaluate_window(
        candles_by_timeframe, symbol=symbol, decision_timeframe=timeframe,
        closed=closed, start_index=in_sample_start_index, end_index=in_sample_end_index,
        label="IN_SAMPLE", window_index=0, config=config,
    )
    oos_windows: list[EvaluationWindow] = []
    cursor = in_sample_end_index + 1
    for window_index, size in enumerate(sizes, start=1):
        start_index = cursor
        end_index = cursor + size - 1
        cursor = end_index + 1
        oos_windows.append(_evaluate_window(
            candles_by_timeframe, symbol=symbol, decision_timeframe=timeframe,
            closed=closed, start_index=start_index, end_index=end_index,
            label="OUT_OF_SAMPLE", window_index=window_index, config=config,
        ))
    oos_trades = tuple(
        sorted(
            (trade for window in oos_windows for trade in window.report.trades),
            key=lambda trade: (trade.exit_timestamp, trade.entry_timestamp, trade.timeframe.value),
        )
    )
    oos_metrics = _metrics(oos_trades) if oos_windows else None
    oos_by_regime = metrics_by_regime(oos_trades)
    if oos_metrics is not None:
        if oos_metrics.total_trades < config.minimum_sample_trades:
            warnings.append(
                f"Insufficient out-of-sample sample across windows: {oos_metrics.total_trades} trades; "
                f"configured minimum is {config.minimum_sample_trades}."
            )
        if oos_metrics.total_trades == 0:
            warnings.append("No hypothetical trades completed in any out-of-sample window.")
        if oos_metrics.total_trades and not any(t.net_pnl_price_units < 0 for t in oos_trades):
            warnings.append("Out-of-sample profit factor is undefined: no losing hypothetical trades were observed.")
        truncated = sum(1 for trade in oos_trades if trade.exit_reason == "evaluation_end")
        if truncated:
            warnings.append(
                f"{truncated} out-of-sample hypothetical trade(s) reached a window end before max_holding_bars "
                "and exited at that window's final close (evaluation_end)."
            )
    return WalkForwardResult(
        symbol, timeframe, cutoff, in_sample_window, tuple(oos_windows),
        oos_metrics, oos_by_regime, tuple(warnings), assumptions,
    )


def walk_forward_windows(
    candles_by_timeframe: Mapping[Timeframe, Sequence[Candle]], *,
    symbol: str,
    as_of: datetime,
    config: WalkForwardConfig,
) -> tuple[WalkForwardResult, ...]:
    """Evaluate configured decision timeframes separately; results are grouped by timeframe."""
    return tuple(
        evaluate_timeframe_windows(
            candles_by_timeframe, symbol=symbol, as_of=as_of,
            timeframe=timeframe, config=config,
        )
        for timeframe in config.decision_timeframes
    )


def sensitivity_analysis(
    candles_by_timeframe: Mapping[Timeframe, Sequence[Candle]], *,
    symbol: str,
    as_of: datetime,
    config: BacktestConfig,
    spread_values: Sequence[float] | None = None,
    slippage_values: Sequence[float] | None = None,
    commission_values: Sequence[float] | None = None,
) -> tuple[SensitivityPoint, ...]:
    """One-factor-at-a-time sensitivity around fixed base assumptions.

    Each point uses the same fixed rules, decision timestamps and OOS boundary;
    only the named cost assumption changes. This is descriptive robustness
    reporting, not cost optimization or a statistical significance test.
    """
    points: list[SensitivityPoint] = []

    def append(label: str, point_config: BacktestConfig) -> None:
        report = walk_forward_validate(candles_by_timeframe, symbol=symbol, as_of=as_of, config=point_config)
        points.append(SensitivityPoint(
            label, point_config.spread_price_units, point_config.slippage_price_units,
            point_config.commission_per_unit_per_side, point_config.transaction_cost_per_unit_per_side,
            report,
        ))

    append("base", config)
    for value in spread_values if spread_values is not None else (config.spread_price_units,):
        append(f"spread={value:g}", replace(config, spread_price_units=float(value)))
    for value in slippage_values if slippage_values is not None else (config.slippage_price_units,):
        append(f"slippage={value:g}", replace(config, slippage_price_units=float(value)))
    for value in commission_values if commission_values is not None else (config.commission_per_unit_per_side,):
        append(f"commission={value:g}", replace(config, commission_per_unit_per_side=float(value)))
    return tuple(points)


def _evaluate_window(
    candles_by_timeframe: Mapping[Timeframe, Sequence[Candle]], *,
    symbol: str, decision_timeframe: Timeframe, closed: Sequence[Candle],
    start_index: int, end_index: int, label: str, window_index: int, config: WalkForwardConfig,
) -> EvaluationWindow:
    start_time = _close_time(closed[start_index])
    end_time = _close_time(closed[end_index])
    window_data: dict[Timeframe, Sequence[Candle]] = {}
    for timeframe, stream in candles_by_timeframe.items():
        if not stream:
            continue
        if timeframe is decision_timeframe:
            window_data[timeframe] = closed[:end_index + 1]
        else:
            window_data[timeframe] = [
                candle for candle in stream
                if candle.timestamp + timedelta(seconds=candle.timeframe.seconds) <= end_time
            ]
    backtest_config = BacktestConfig(
        out_of_sample_start=start_time,
        spread_price_units=config.spread_price_units,
        decision_timeframes=(decision_timeframe,),
        transaction_cost_per_unit_per_side=config.transaction_cost_per_unit_per_side,
        entry_wait_bars=config.entry_wait_bars,
        max_holding_bars=config.max_holding_bars,
        minimum_sample_trades=config.minimum_sample_trades,
        analysis_config=config.analysis_config,
        scenario_config=replace(config.scenario_config, decision_timeframe=decision_timeframe),
        slippage_price_units=config.slippage_price_units,
        commission_per_unit_per_side=config.commission_per_unit_per_side,
        account_equity=config.account_equity,
        risk_per_trade_fraction=config.risk_per_trade_fraction,
    )
    report = walk_forward_validate(window_data, symbol=symbol, as_of=end_time, config=backtest_config)
    return EvaluationWindow(label, window_index, start_time, end_time, report)


def _empty_result(
    symbol: str, timeframe: Timeframe, cutoff: datetime,
    warnings: list[str], assumptions: tuple[str, ...],
) -> WalkForwardResult:
    return WalkForwardResult(
        symbol, timeframe, cutoff, None, (), None, (), tuple(warnings), assumptions,
    )
