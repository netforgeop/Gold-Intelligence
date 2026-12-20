"""Deterministic, read-only technical analysis over normalized market candles."""

from .indicators import calculate_atr, calculate_ema, calculate_rsi
from .models import IndicatorSeries
from .structure import (
    BreakKind,
    ConfirmationStatus,
    StructureAnalysis,
    StructureBias,
    StructureBreak,
    SwingClassification,
    SwingKind,
    SwingPoint,
    analyze_structure,
)
from .levels import LevelAnalysis, LevelConfig, LevelTouch, PriceLevel, detect_support_resistance
from .zones import (
    SupplyDemandZone, ZoneAnalysis, ZoneConfig, ZoneDirection, ZoneFreshness,
    ZoneState, detect_supply_demand,
)
from .multi_timeframe import MultiTimeframeConfig, analyze_multi_timeframe
from .multi_timeframe_models import (
    Availability, Direction, EvidenceConflict, EvidenceItem, Freshness,
    Momentum, MultiTimeframeReport, MultiTimeframeSummary, SummaryState,
    TimeframeAnalysis,
)
from .scenarios import (
    MarketScenario, PriceReference, ScenarioConfig, ScenarioKind, ScenarioStatus,
    generate_scenarios,
)
from .backtest import (
    BacktestConfig, classify_market_regime, metrics_by_regime, walk_forward_validate,
)
from .backtest_models import BacktestReport, HypotheticalTrade, PerformanceMetrics, SimulatedOutcome
from .validation import (
    EvaluationWindow, SensitivityPoint, WalkForwardConfig, WalkForwardResult,
    evaluate_timeframe_windows, sensitivity_analysis, walk_forward_windows,
)
from .scenario_quality import (
    ResolvedScenario, ScenarioQualityConfig, ScenarioQualityRecord, ScenarioQualityReport,
    ScenarioResolution, resolve_scenario, track_scenarios,
)
from .data_quality import CandleGap, DataQualityReport, inspect_candle_data

__all__ = [
    "IndicatorSeries", "calculate_ema", "calculate_rsi", "calculate_atr",
    "BreakKind", "ConfirmationStatus", "StructureAnalysis", "StructureBias",
    "StructureBreak", "SwingClassification", "SwingKind", "SwingPoint",
    "analyze_structure", "LevelAnalysis", "LevelConfig", "LevelTouch", "PriceLevel",
    "detect_support_resistance", "SupplyDemandZone", "ZoneAnalysis", "ZoneConfig",
    "ZoneDirection", "ZoneFreshness", "ZoneState", "detect_supply_demand",
    "MultiTimeframeConfig", "analyze_multi_timeframe", "Availability", "Direction",
    "EvidenceConflict", "EvidenceItem", "Freshness", "Momentum", "MultiTimeframeReport",
    "MultiTimeframeSummary", "SummaryState", "TimeframeAnalysis", "MarketScenario",
    "PriceReference", "ScenarioConfig", "ScenarioKind", "ScenarioStatus",
    "generate_scenarios", "BacktestConfig", "walk_forward_validate", "BacktestReport",
    "HypotheticalTrade", "PerformanceMetrics", "SimulatedOutcome",
    "classify_market_regime", "metrics_by_regime", "WalkForwardConfig", "WalkForwardResult",
    "EvaluationWindow", "SensitivityPoint", "evaluate_timeframe_windows",
    "walk_forward_windows", "sensitivity_analysis", "ScenarioQualityConfig",
    "ScenarioQualityRecord", "ScenarioQualityReport", "ScenarioResolution",
    "ResolvedScenario", "resolve_scenario", "track_scenarios", "CandleGap",
    "DataQualityReport", "inspect_candle_data",
]
