"""Small synchronous analysis adapter, intended to be called only by a worker."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Mapping, Sequence

from gold_intelligence.analysis.multi_timeframe import MultiTimeframeConfig, analyze_multi_timeframe
from gold_intelligence.analysis.multi_timeframe_models import MultiTimeframeReport
from gold_intelligence.analysis.scenarios import MarketScenario, ScenarioConfig, generate_scenarios
from gold_intelligence.market_data.models import Candle, Timeframe


@dataclass(frozen=True, slots=True)
class DashboardAnalysis:
    report: MultiTimeframeReport
    scenarios: tuple[MarketScenario, ...]
    calculated_at: datetime


def analyze_dashboard_snapshot(
    candles_by_timeframe: Mapping[Timeframe, Sequence[Candle]], *,
    symbol: str,
    as_of: datetime | None = None,
    analysis_config: MultiTimeframeConfig = MultiTimeframeConfig(),
    scenario_config: ScenarioConfig = ScenarioConfig(),
) -> DashboardAnalysis:
    """Calculate a point-in-time snapshot. Caller must provide broker candles."""
    cut = as_of or datetime.now(timezone.utc)
    report = analyze_multi_timeframe(candles_by_timeframe, symbol=symbol, as_of=cut, config=analysis_config)
    scenarios = generate_scenarios(report, config=scenario_config)
    return DashboardAnalysis(report, scenarios, datetime.now(timezone.utc))
