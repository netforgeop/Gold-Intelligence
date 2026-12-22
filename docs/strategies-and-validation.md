# Strategy engine, trade validation and strategy backtesting

## Overview

The strategy engine adds an independent, deterministic layer between the existing
technical analysis and the dashboard/AI. It never places orders. Prices always come
from broker candles, confirmed levels/zones/swings or volatility-based stop bounds.

Pipeline for the selected decision timeframe:

1. `analysis/regime.py` classifies the market regime from closed candles: TREND_UP,
   TREND_DOWN, RANGE, BREAKOUT, FALSE_BREAKOUT or UNDEFINED, plus volatility regime
   (LOW / NORMAL / HIGH / UNKNOWN) from ATR versus its recent average and an
   efficiency ratio.
2. Seven independent strategy modules run on the decision timeframe with the same
   `StrategyResult` interface: direction, pattern, price zones, stop level, entry
   conditions, invalidation, supporting/contradicting evidence, confidence (0..1),
   freshness and explanation.
   - `trend_following` — EMA20/50 alignment + structure bias + momentum pullback.
   - `breakout` — recent confirmed BOS/CHoCH with close beyond the broken level.
   - `liquidity_sweep` — wick beyond a prior swing/20-bar extreme with close back inside.
   - `order_blocks_fvg` — unmitigated 3-candle fair value gaps and order blocks from
     the last confirmed structure break.
   - `supply_demand` — active confirmed supply/demand zones near price.
   - `mean_reversion` — RSI extremes at confirmed range boundaries (range/low-vol only).
   - `wyckoff` — trading-range spring/upthrust with tick-volume check.
3. `analysis/strategies/engine.py` aggregates votes. Opposite directions are preserved
   as `contradicting`; they are never averaged away. With conflicting scores the
   consensus is NEUTRAL and the setup becomes WAIT. Higher-timeframe bias (D1/H4/H1/M30
   above the decision timeframe) is computed from fresh timeframes only.
4. `analysis/trade_setup.py` validates a trade setup or explicitly returns WAIT.

## Trade setup validation rules

- Data must be fresh and complete for the decision timeframe; otherwise WAIT.
- Consensus direction must exist; otherwise WAIT (`NO_CONSENSUS` / `STRATEGY_CONFLICT`).
- A strong opposite higher-timeframe bias blocks the setup (`HIGHER_TIMEFRAME_CONFLICT`).
  When no higher timeframe is fresh, the decision-timeframe trend regime acts as proxy.
- Entry candidates come from supporting strategies' zones (or nearest confirmed level)
  on the correct side of the executable price: BUY uses ask, SELL uses bid.
- Entry type: MARKET when the zone is within `market_entry_atr` of executable price;
  otherwise PENDING with the entry zone. A PENDING setup is never described as an
  immediate opportunity.
- Rejections: zone broken (`ENTRY_ZONE_BROKEN`), zone too far (`ENTRY_TOO_FAR`).
- Stop must be on the correct side and sourced from a supporting strategy or a
  confirmed swing. Distances below `min_stop_atr` are widened (`STOP_WIDENED_TO_MIN_ATR`)
  which removes cent-sized stops; distances above `max_stop_atr` are rejected.
- Costs: bid/ask side entry, spread + slippage + commission per side are included in
  risk and reward. RR = (target distance − round-trip cost) / (stop distance + cost).
- Targets come from opposing confirmed resistances/supports, supply/demand zones and
  confirmed swing highs/lows. Up to three targets; each must pass minimum distance
  after costs and minimum risk/reward. No target is invented: when price is making new
  highs/lows and every confirmed opposing level is already behind current price,
  deterministic volatility-projection targets (`1.25`, `2`, `3`, `4` × ATR from entry,
  labelled "ATR projection") are used only if at least `min_projection_bars` closed
  candles exist and the price lies beyond current executable price. Passed structural
  targets are skipped; when none remain and projection is not possible the setup is
  rejected with `TARGET_ALREADY_REACHED`.
- A SELL target can never be above current bid and a BUY target can never be below
  current ask, so the old defect of a SELL whose take-profit was already behind the
  market is impossible. Structural targets already passed by current price are skipped
  and the setup is rejected with `TARGET_ALREADY_REACHED` when no valid target remains.
- Defaults: `min_risk_reward=1.5`, `min_stop_atr=0.7`, `max_stop_atr=3.0`,
  `market_entry_atr=0.35`, `max_pending_distance_atr=2.5`, `max_setup_age_bars=5`.
  All fields are configurable in `TradeSetupConfig`; thresholds should be tested with
  sensitivity runs, not assumed optimal.
- Valid setups carry expiration time (`as_of + max_setup_age_bars × timeframe`), the
  supporting/contradicting strategy names, regime, volatility, evidence quality, and a
  Persian explanation (`explanation_fa`). Invalid setups carry reason codes and a
  Persian WAIT explanation.

## AI analyst alignment

`services/enrichment.py:build_technical_snapshot()` sends strategies, consensus, market
regime and the validated `trade_setup` to the model. The prompt requires Persian only
and asks the model to explain validity, disagreements, structure, confirmed versus
developing evidence, and the alternative scenario. After the model answers,
`align_advisor_with_setup()` forces:

- `action` = validated setup action (invalid/WAIT setup can never become BUY/SELL);
- `entry`, `stop_loss`, `take_profit` copied from the validated setup only;
- `target` built deterministically from TP1 (or the WAIT sentence);
- if the model chose a different action, `summary` is replaced by the deterministic
  setup explanation;
- common English trading words are translated to Persian.

The deterministic `TradeSetupPanel` in the dashboard shows the validated setup even
without AI configured.

## Strategy backtesting (`analysis/strategy_backtest.py`)

- Decisions use closed candles only up to the signal bar; entry occurs on the next bar
  open (MARKET) or the first touch of the pending zone within `pending_expiry_bars`.
- Same-bar stop-first conservative exit; expiration closes at the bar close after
  `max_hold_bars`. Costs applied on both sides (half spread + slippage + commission).
- One sequential position at a time; R multiple = net PnL / initial stop risk.
- Splits trades into IN_SAMPLE and OUT_OF_SAMPLE by `oos_fraction`; metrics include
  trades, wins/losses/expired, win rate, profit factor, expectancy (R), total R,
  maximum drawdown (R), maximum consecutive losses, net PnL and trade frequency per
  100 evaluation bars. Warnings flag insufficient out-of-sample sample size (< `min_oos_trades`).
- `parameter_sensitivity()` runs a supplied grid of (min_risk_reward, min_stop_atr)
  values without fitting.
- `compare_with_scenario_engine()` runs the existing scenario backtest where possible
  and returns both reports for comparison; results remain hypothetical.
- Limitations: the isolated strategy replay uses one decision timeframe, has no
  higher-timeframe filter, no intrabar path replay and no claim of profitability.

## Commands

```bash
PYTHONPATH=src .venv/Scripts/python.exe -m pytest -q tests/test_strategy_engine.py tests/test_trade_validation.py tests/test_strategy_backtest.py
```
