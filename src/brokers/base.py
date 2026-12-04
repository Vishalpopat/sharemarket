"""Broker-agnostic interface. Every data source (mStock, Yahoo, later others) implements BrokerClient."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Optional, Protocol, runtime_checkable

import pandas as pd

IST = "Asia/Kolkata"
CANDLE_COLUMNS = ["open", "high", "low", "close", "volume"]

# Intervals the engine uses. Adapters translate them to their own codes.
INTERVALS = ("1m", "5m", "15m", "1h", "1d")


@dataclass(frozen=True)
class Instrument:
    symbol: str                 # engine-wide symbol, e.g. "NIFTY", "RELIANCE"
    kind: str                   # "INDEX" | "EQ" | "OPT" | "FUT"
    exchange: str = "NSE"
    lot_size: int = 1
    tick_size: float = 0.05
    broker_token: Optional[str] = None
    expiry: Optional[date] = None
    strike: Optional[float] = None
    option_type: Optional[str] = None  # "CE" | "PE"


@dataclass
class OptionQuote:
    strike: float
    option_type: str            # "CE" | "PE"
    expiry: date
    ltp: float
    bid: Optional[float] = None
    ask: Optional[float] = None
    oi: Optional[int] = None
    volume: Optional[int] = None
    iv: Optional[float] = None  # annualised, as a fraction (0.14 = 14%)


@dataclass
class OptionChain:
    underlying: str
    spot: float
    expiry: date
    quotes: list[OptionQuote] = field(default_factory=list)
    fetched_at: datetime = field(default_factory=datetime.now)


class NotSupported(Exception):
    """Raised when a broker cannot provide a capability (e.g. Yahoo has no option chain)."""


@runtime_checkable
class BrokerClient(Protocol):
    name: str

    def login(self) -> None: ...

    def historical(self, symbol: str, interval: str, start: datetime, end: datetime) -> pd.DataFrame:
        """Return candles indexed by tz-aware IST timestamps with CANDLE_COLUMNS."""
        ...

    def quote(self, symbols: list[str]) -> dict[str, float]: ...

    def option_chain(self, underlying: str, expiry: Optional[date] = None) -> OptionChain: ...

    def place_order(self, *args, **kwargs):
        """Order placement is deliberately not implemented yet; it will require an explicit user confirm."""
        raise NotImplementedError("Order placement is not enabled")


def empty_candles() -> pd.DataFrame:
    return pd.DataFrame(columns=CANDLE_COLUMNS, index=pd.DatetimeIndex([], tz=IST, name="ts"))
