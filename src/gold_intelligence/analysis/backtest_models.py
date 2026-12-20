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
    gross_pnl_price_units: float = 0.0
    total_commission_price_units: float = 0.0
    total_spread_cost_price_units: float = 0.0
    total_slippage_cost_price_units: float = 0.0
    gross_pnl_account: float = 0.0
    net_pnl_account: float = 0.0
    average_planned_risk_per_unit: float | None = None
    average_position_units: float | None = None
    average_r_multiple: float | None = None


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
    gross_pnl_price_units: float = 0.0
    commission_price_units: float = 0.0
    spread_cost_price_units: float = 0.0
    slippage_cost_price_units: float = 0.0
    planned_risk_per_unit: float = 0.0
    position_units: float = 0.0
    risk_amount_account: float = 0.0
    gross_pnl_account: float = 0.0
    net_pnl_account: float = 0.0
    r_multiple: float | None = None
    regime: str = "UNKNOWN"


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
    slippage_price_units: float = 0.0
    commission_per_unit_per_side: float = 0.0
    account_equity: float = 10000.0
    risk_per_trade_fraction: float = 0.01
    by_regime: tuple[tuple[str, PerformanceMetrics], ...] = ()
    truncated_exits: int = 0
