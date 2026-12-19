"""Read-only market data provider contract and MT5 adapter."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Protocol, Sequence

from .models import Candle, Tick, Timeframe


class MarketDataError(RuntimeError):
    """Provider operation failed or returned unusable data."""


class MarketDataProvider(Protocol):
    def connect(self) -> bool: ...
    def disconnect(self) -> None: ...
    def is_connected(self) -> bool: ...
    def get_tick(self, symbol: str) -> Tick: ...
    def get_candles(self, symbol: str, timeframe: Timeframe, count: int) -> list[Candle]: ...


class MT5Provider:
    """Read-only MetaTrader 5 adapter. No order APIs are exposed or called."""

    def __init__(self, terminal_path: str | None = None, *, api: Any | None = None) -> None:
        if api is None:
            try:
                import MetaTrader5 as api  # type: ignore[import-not-found]
            except ImportError as exc:
                raise MarketDataError("MetaTrader5 package is not installed") from exc
        self._api = api
        self._terminal_path = terminal_path
        self._connected = False

    def connect(self) -> bool:
        result = self._api.initialize(path=self._terminal_path) if self._terminal_path else self._api.initialize()
        self._connected = bool(result)
        if not self._connected:
            raise MarketDataError(f"MT5 initialization failed: {self._api.last_error()}")
        return True

    def disconnect(self) -> None:
        if self._connected:
            self._api.shutdown()
        self._connected = False

    def is_connected(self) -> bool:
        if not self._connected:
            return False
        try:
            self._connected = self._api.terminal_info() is not None
        except Exception:
            self._connected = False
        return self._connected

    def get_tick(self, symbol: str) -> Tick:
        self._require_connection()
        if not self._api.symbol_select(symbol, True):
            raise MarketDataError(f"MT5 symbol unavailable: {symbol}")
        raw = self._api.symbol_info_tick(symbol)
        if raw is None:
            raise MarketDataError(f"MT5 returned no tick for {symbol}: {self._api.last_error()}")
        stamp = datetime.fromtimestamp(float(raw.time), tz=timezone.utc)
        return Tick(symbol, float(raw.bid), float(raw.ask), stamp, datetime.now(timezone.utc))

    def get_candles(self, symbol: str, timeframe: Timeframe, count: int) -> list[Candle]:
        self._require_connection()
        if count <= 0:
            raise ValueError("count must be positive")
        if not self._api.symbol_select(symbol, True):
            raise MarketDataError(f"MT5 symbol unavailable: {symbol}")
        mt5_tf = getattr(self._api, f"TIMEFRAME_{timeframe.value}")
        raw_rates: Sequence[Any] | None = self._api.copy_rates_from_pos(symbol, mt5_tf, 0, count)
        if raw_rates is None or len(raw_rates) == 0:
            raise MarketDataError(f"MT5 returned no candles for {symbol} {timeframe.value}: {self._api.last_error()}")
        candles: list[Candle] = []
        for row in raw_rates:
            candles.append(Candle(
                symbol=symbol, timeframe=timeframe,
                timestamp=datetime.fromtimestamp(float(row["time"]), tz=timezone.utc),
                open=float(row["open"]), high=float(row["high"]), low=float(row["low"]),
                close=float(row["close"]), tick_volume=int(row["tick_volume"]),
            ))
        return candles

    def _require_connection(self) -> None:
        if not self.is_connected():
            raise MarketDataError("MT5 is disconnected")
