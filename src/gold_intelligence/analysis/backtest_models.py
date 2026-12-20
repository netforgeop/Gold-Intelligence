"""Typed historical validation outputs. These records are simulated outcomes, not orders."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import Enum

from gold_intelligence.market_data.models import Timeframe
from .scenarios import ScenarioKind


class SimulatedOutcome(str, Enum):
    WIN = "WIN"
    LOSS = "LOSS"
    BREAKEVEN = "BREAKEVEN"
    EXPIRED = "EXPIRED"


@dataclass(frozen=True, slots=True)
class PerformanceMetrics:
    total_trades: int
    wins: int
    losses: int
    breakeven: int
    win_rate: float | None
    profit_factor: float | None
    expectancy_price_units: float | None
    maximum_drawdown_price_units: float
    average_planned_risk_reward: float | None
    maximum_consecutive_losses: int
    net_pnl_price_units: float


@dataclass(frozen=True, slots=True)
class HypotheticalTrade:
    scenario: ScenarioKind
    timeframe: Timeframe
    signal_timestamp: datetime
    entry_timestamp: datetime
    exit_timestamp: datetime
    entry_price: float
    exit_price: float
    stop_reference: float
    target_reference: float
    net_pnl_price_units: float
    planned_risk_reward: float
    holding_bars: int
    outcome: SimulatedOutcome
    exit_reason: str
    evidence_ids: tuple[str, ...]
    assumptions_note: str


@dataclass(frozen=True, slots=True)
class BacktestReport:
    symbol: str
    as_of: datetime
    out_of_sample_start: datetime
    development_start: datetime | None
    evaluation_timeframes: tuple[Timeframe, ...]
    spread_price_units: float
    transaction_cost_per_unit_per_side: float
    signals_evaluated: int
    skipped_signals: int
    trades: tuple[HypotheticalTrade, ...]
    overall: PerformanceMetrics
    long_performance: PerformanceMetrics
    short_performance: PerformanceMetrics
    by_timeframe: tuple[tuple[Timeframe, PerformanceMetrics], ...]
    warnings: tuple[str, ...]
    assumptions: tuple[str, ...]
