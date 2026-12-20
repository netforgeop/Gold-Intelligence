from datetime import datetime, timedelta, timezone

import pytest

from gold_intelligence.analysis.indicators import calculate_atr, calculate_ema, calculate_rsi
from gold_intelligence.market_data.models import Candle, Timeframe


def candles(closes, highs=None, lows=None):
    start = datetime(2025, 1, 1, tzinfo=timezone.utc)
    highs = highs or [close + 1 for close in closes]
    lows = lows or [close - 1 for close in closes]
    return [Candle("XAUUSD", Timeframe.M1, start + timedelta(minutes=i), close,
                   highs[i], lows[i], close, 10, provider="test")
            for i, close in enumerate(closes)]


def test_ema_uses_sma_seed_and_explicit_warmup():
    result = calculate_ema(candles([10, 11, 12, 13, 14]), 3)
    assert result.name == "EMA3"
    assert result.values[:2] == (None, None)
    assert result.values[2:] == pytest.approx((11.0, 12.0, 13.0))


def test_ema_insufficient_history_is_none_not_fabricated():
    assert calculate_ema(candles([10, 11]), 3).values == (None, None)


def test_rsi_wilder_warmup_gain_loss_and_flat_edges():
    increasing = calculate_rsi(candles([10, 11, 12, 13, 14]), 3)
    assert increasing.values[:3] == (None, None, None)
    assert increasing.values[3:] == pytest.approx((100.0, 100.0))
    decreasing = calculate_rsi(candles([14, 13, 12, 11]), 3)
    assert decreasing.values[3] == 0.0
    flat = calculate_rsi(candles([10, 10, 10, 10]), 3)
    assert flat.values[3] == 50.0


def test_rsi_insufficient_changes_returns_none():
    assert calculate_rsi(candles([10, 11, 12]), 3).values == (None, None, None)


def test_atr_uses_true_range_and_wilder_smoothing():
    data = candles([10, 11, 10, 12], highs=[11, 13, 12, 15], lows=[9, 10, 8, 11])
    result = calculate_atr(data, 2)
    # TRs are 3, 4, 5; seed=(3+4)/2, then Wilder update with TR=5.
    assert result.values[:2] == (None, None)
    assert result.values[2] == pytest.approx(3.5)
    assert result.values[3] == pytest.approx(4.25)


def test_atr_insufficient_history_returns_none():
    assert calculate_atr(candles([10, 11]), 2).values == (None, None)


def test_invalid_period_and_nonchronological_input_rejected():
    with pytest.raises(ValueError, match="positive"):
        calculate_ema(candles([10]), 0)
    data = candles([10, 11, 12])
    with pytest.raises(ValueError, match="chronological"):
        calculate_ema([data[0], data[2], data[1]], 2)


def test_indicators_do_not_depend_on_future_candles():
    source = candles([10, 11, 12, 13, 14, 1000])
    prefix = calculate_ema(source[:5], 3)
    full = calculate_ema(source, 3)
    assert full.values[:2] == prefix.values[:2]
    assert full.values[2:5] == pytest.approx(prefix.values[2:])
