# Open-source strategy research (Phase 2)

Date: 2026-12-21. Scope: find reputable open-source implementations of price action,
Smart Money Concepts / ICT, liquidity, order blocks, fair value gaps, supply and demand,
Wyckoff, support/resistance, volatility/regime and walk-forward validation. Goal: compare
algorithms before implementing our own deterministic, causal modules for XAUUSD.

No third-party code was copied or installed. Every item below was evaluated from its
public repository documentation/source snippets and known maintenance signals.

## Candidates reviewed

| Project | Concepts | Activity / licence | Dependencies | Look-ahead / repaint notes | Verdict for XAUUSD |
|---|---|---|---|---|---|
| joshyattridge/smart-money-concepts | FVG, OB, liquidity, swing highs/lows | Last release 0.0.26 (Mar 2025); MIT | pandas, numpy | Confirmation and mitigation are indexed explicitly; users must only use confirmed rows and ignore current forming bar | Strong reference for definitions (3-candle FVG, last opposite candle before displacement). Not adopted: adds pandas pipeline and we already have our own candle models |
| Yousuf6273/smc-backtester | FVG, OB, BOS/CHoCH, OTE, backtest on gold proxy | Active 2026; licence not clear from search result | Streamlit/pandas | States lookahead-free by construction and tests it | Useful ideas (sweep + FVG + R-multiple backtest). Not adopted: licence unclear, UI dependency |
| Khaymat/pyvsmc | FVG, swings, BOS/CHOCH, OB, liquidity sweeps | Active 2026 | NumPy, Numba, Polars | Vectorised first-cross detectors; Numba JIT | Fast reference. Not adopted: Numba/Polars not needed and add heavy dependencies |
| Louisjzhao/smc-toolkit | Swings, BOS, CHoCH, OB, FVG | MIT, 2025 | pandas, numpy | Vectorised; confirmed vs internal structure separated | Good secondary reference. Not adopted (same reason as above) |
| darkosedam-svg/ict-smc-detector | FVG, OB, BOS only | Active 2026, tests + CI | light | Pure detection, no signals | Useful test-oriented layout. Not adopted |
| itsmustafa119/structure-scope | SMC dashboard for XAUUSD, liquidity pools, sessions | 2026 | MT5/pandas | Refreshes on completed candles | Conceptual reference for gold. Not adopted |
| DaruFinance/quant-research-framework | Walk-forward, robustness, fees/slippage, overfitting metrics | 2026 | Python (+Rust port) | Ledger-level no-look-ahead invariant tests | Good validation checklist. Not adopted: our own module already models costs and we add strategy-specific validation |
| Iyanuoluwa007/backtest-leakage-audit | Look-ahead and overfitting audit | 2026 | Python | Future-scramble test | Idea adopted in tests: verify the engine gives identical results when future candles are appended |
| kernc/backtesting.py | Backtesting engine | Active 2026; AGPL-3.0 | numpy, pandas | Standard OHLC engine | Not adopted: AGPL copyleft and no strategy-level validation |
| polakowo/vectorbt | Vectorised backtesting | Active; Apache 2.0 + Commons Clause | Numba, pandas | Fast but signal-timing pitfalls (same-bar fills) | Not adopted: licence is not OSI and it is a large dependency |
| mementum/backtrader | Event-driven engine | GPL-3.0; no release since 2023 | Python | Mature | Not adopted: stale, GPL |
| ednunezg/pytrendline | Trendline S/R detection | Old (2021) | pandas, matplotlib | O(n^3)-style scanning | Not adopted; our confirmed swing-cluster levels are more suitable |
| binfen1/Wyckoff-Analysis, EricCatalan/Trading-POC, shadowmarketai/mkumaran-trading-os, RinNguyens/rinng | Wyckoff spring/upthrust, accumulation/distribution, SOS/SOW | Mixed; licences unclear on some | pandas | Several use causal "known_at" timestamps; discretionary parts are not mechanical | Definition reference only: range + spring/upthrust with close back inside and volume confirmation. Implemented from scratch |

## Decisions for Gold Intelligence

1. Keep the pure-Python deterministic core (no new runtime dependencies).
2. Use definitions that are causal and confirmed only:
   - Synthetic liquidity sweep: wick beyond a prior confirmed swing/20-bar extreme, close back inside, known at bar close.
   - Fair value gap: three consecutive closed candles where candle 3 low > candle 1 high (bullish) or candle 3 high < candle 1 low (bearish), tracked until mitigated.
   - Order block: last opposite-colour candle before a confirmed displacement/BOS candle, invalidated on close beyond its far edge.
   - Wyckoff range: low-efficiency box; spring/upthrust = sweep of range edge with close back inside and volume contraction/expansion check on tick volume.
3. Strategies are independent modules. Each returns its own direction, levels, conditions, invalidation, evidence, freshness and confidence. Disagreement is recorded, not averaged away.
4. Trade validation is separate from strategies. The engine only supplies directional evidence; the validator decides MARKET vs PENDING, stop distance, targets, R:R after costs, expiry, and rejects expired or invalid setups.
5. Backtests consume only closed candles up to the evaluation bar, use next-bar entry, conservative same-bar stop-first handling, configurable spread/slippage/commission, out-of-sample splits, parameter sensitivity, consecutive-loss and drawdown metrics. A future-masking test checks no look-ahead.
