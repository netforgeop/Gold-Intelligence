"""Tests for the modular strategy engine, regime classification and snapshot integration."""
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from gold_intelligence.analysis.multi_timeframe import MultiTimeframeConfig
from gold_intelligence.analysis.scenarios import ScenarioConfig
from gold_intelligence.analysis.strategies import STRATEGY_MODULES, StrategyConfig, evaluate_strategies
from gold_intelligence.analysis.dashboard_service import analyze_dashboard_snapshot
from gold_intelligence.analysis.trade_setup import Action, EntryType, TradeSetupConfig
from gold_intelligence.market_data.models import Candle, Timeframe

from test_dashboard_ui import synthetic_candles

START = datetime(2026, 1, 1, tzinfo=timezone.utc)
NAMES = {module.NAME for module in STRATEGY_MODULES}


def test_every_strategy_is_an_independent_module_with_common_interface():
    assert NAMES == {
        "trend_following", "breakout", "liquidity_sweep", "order_blocks_fvg",
        "supply_demand", "mean_reversion", "wyckoff",
    }
    for module in STRATEGY_MODULES:
        assert callable(module.evaluate)
        assert module.NAME and module.CATEGORY


def _snapshot(timeframe=Timeframe.M15, count=320, spread=0.2, **kwargs):
    candles = synthetic_candles(timeframe, count)
    as_of = candles[-1].timestamp + timedelta(seconds=timeframe.seconds)
    config = MultiTimeframeConfig(timeframes=(timeframe,))
    return analyze_dashboard_snapshot(
        {timeframe: candles}, symbol="XAUUSD", as_of=as_of, analysis_config=config,
        scenario_config=ScenarioConfig(timeframe), spread_price_units=spread, include_backtest=False,
        **kwargs,
    ), candles, as_of


def test_snapshot_contains_strategy_evaluation_and_validated_setup():
    snapshot, _, _ = _snapshot()
    evaluation = snapshot.strategy_evaluation
    setup = snapshot.trade_setup
    assert evaluation is not None and setup is not None
    assert {result.strategy for result in evaluation.results} == NAMES
    assert evaluation.regime.primary.value in {
        "TREND_UP", "TREND_DOWN", "RANGE", "BREAKOUT", "FALSE_BREAKOUT", "UNDEFINED",
    }
    for result in evaluation.results:
        assert 0.0 <= result.confidence <= 1.0
        assert result.direction.value in {"BULLISH", "BEARISH", "NEUTRAL"}
        if not result.applicable:
            assert result.direction.value == "NEUTRAL"
        assert result.explanation and result.freshness
    assert setup.action.value in {"BUY", "SELL", "WAIT"}
    if setup.action is not Action.WAIT:
        assert setup.valid
        assert setup.entry_type in (EntryType.MARKET, EntryType.PENDING)
        assert setup.supporting_strategies
        assert setup.evidence_quality != "NONE"
        assert setup.targets and 1 <= len(setup.targets) <= 3
        entry = setup.entry_price
        assert entry is not None and setup.stop_loss is not None
        if setup.action is Action.BUY:
            assert setup.stop_loss < entry < setup.targets[0].price
        else:
            assert setup.stop_loss > entry > setup.targets[0].price
        for target in setup.targets:
            assert target.risk_reward >= 1.5
        assert setup.risk_reward == setup.targets[0].risk_reward
        assert setup.expiration_utc > setup.as_of
        assert setup.explanation_fa and "ستاپ" in setup.explanation_fa
    else:
        assert not setup.valid
        assert setup.targets == () and setup.entry_price is None
        assert setup.reasons and "صبر کن" in setup.explanation_fa


def test_setup_respects_min_risk_reward_threshold_and_spread():
    candles = synthetic_candles(Timeframe.M15, 320)
    as_of = candles[-1].timestamp + timedelta(seconds=Timeframe.M15.seconds)
    config = MultiTimeframeConfig(timeframes=(Timeframe.M15,))
    loose = analyze_dashboard_snapshot(
        {Timeframe.M15: candles}, symbol="XAUUSD", as_of=as_of, analysis_config=config,
        scenario_config=ScenarioConfig(Timeframe.M15), spread_price_units=0.2,
        include_backtest=False, trade_config=TradeSetupConfig(min_risk_reward=0.5),
    )
    strict = analyze_dashboard_snapshot(
        {Timeframe.M15: candles}, symbol="XAUUSD", as_of=as_of, analysis_config=config,
        scenario_config=ScenarioConfig(Timeframe.M15), spread_price_units=0.2,
        include_backtest=False, trade_config=TradeSetupConfig(min_risk_reward=10.0),
    )
    assert strict.trade_setup is not None
    if strict.trade_setup.valid:
        for target in strict.trade_setup.targets:
            assert target.risk_reward >= 10.0
    if loose.trade_setup is not None and loose.trade_setup.valid:
        assert loose.trade_setup.risk_reward >= 0.5


def test_no_lookahead_future_candles_do_not_change_setup_or_votes():
    candles = synthetic_candles(Timeframe.M15, 200)
    as_of = candles[-1].timestamp + timedelta(seconds=Timeframe.M15.seconds)
    config = MultiTimeframeConfig(timeframes=(Timeframe.M15,))
    base = analyze_dashboard_snapshot(
        {Timeframe.M15: candles}, symbol="XAUUSD", as_of=as_of, analysis_config=config,
        scenario_config=ScenarioConfig(Timeframe.M15), spread_price_units=0.2, include_backtest=False,
    )
    future = synthetic_candles(Timeframe.M15, 260)
    assert future[-1].timestamp > as_of
    extended = analyze_dashboard_snapshot(
        {Timeframe.M15: future}, symbol="XAUUSD", as_of=as_of, analysis_config=config,
        scenario_config=ScenarioConfig(Timeframe.M15), spread_price_units=0.2, include_backtest=False,
    )
    assert base.trade_setup.as_dict() == extended.trade_setup.as_dict()
    assert base.strategy_evaluation.votes() == extended.strategy_evaluation.votes()
    assert base.strategy_evaluation.regime == extended.strategy_evaluation.regime


def test_strategy_engine_reports_disagreement_and_does_not_average_it():
    candles = synthetic_candles(Timeframe.M15, 320)
    as_of = candles[-1].timestamp + timedelta(seconds=Timeframe.M15.seconds)
    config = MultiTimeframeConfig(timeframes=(Timeframe.M15,))
    report = analyze_dashboard_snapshot(
        {Timeframe.M15: candles}, symbol="XAUUSD", as_of=as_of, analysis_config=config,
        scenario_config=ScenarioConfig(Timeframe.M15), include_backtest=False,
    ).report
    evaluation = evaluate_strategies(report, {Timeframe.M15: candles}, Timeframe.M15,
                                     as_of=as_of, analysis_config=config, strategy_config=StrategyConfig())
    directions = {result.direction.value for result in evaluation.results
                  if result.applicable and result.direction.value != "NEUTRAL"}
    if len(directions) > 1:
        assert evaluation.consensus.value == "NEUTRAL" or evaluation.contradicting
        assert "disagree" in evaluation.explanation.lower() or evaluation.contradicting
    if evaluation.consensus.value == "NEUTRAL":
        assert evaluation.evidence_quality == "NONE"


def test_stale_or_missing_decision_timeframe_produces_no_consensus_and_wait():
    candles = synthetic_candles(Timeframe.M15, 120)
    as_of = candles[-1].timestamp + timedelta(hours=12)
    config = MultiTimeframeConfig(timeframes=(Timeframe.M15,))
    snapshot = analyze_dashboard_snapshot(
        {Timeframe.M15: candles}, symbol="XAUUSD", as_of=as_of, analysis_config=config,
        scenario_config=ScenarioConfig(Timeframe.M15), include_backtest=False,
    )
    assert snapshot.strategy_evaluation.consensus.value == "NEUTRAL"
    assert snapshot.strategy_evaluation.evidence_quality == "NONE"
    assert snapshot.trade_setup.action is Action.WAIT
    assert "DATA_STALE" in snapshot.trade_setup.reasons or "NO_CONSENSUS" in snapshot.trade_setup.reasons
    empty = analyze_dashboard_snapshot(
        {}, symbol="XAUUSD", as_of=as_of, analysis_config=config,
        scenario_config=ScenarioConfig(Timeframe.M15), include_backtest=False,
    )
    assert empty.trade_setup.action is Action.WAIT
    assert empty.trade_setup.entry_type is EntryType.NONE
