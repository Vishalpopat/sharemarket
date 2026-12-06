"""Yahoo Finance fallback data source (chart API via requests, no yfinance dependency).

Good for daily history and index/stock intraday candles (5m/15m limited to the last ~60 days).
It has no option chain, so option premiums are estimated from IV when this source is used.
"""
from __future__ import annotations

from datetime import date, datetime
from typing import Optional

import pandas as pd
import requests

from ..marketdata import universe
from .base import CANDLE_COLUMNS, IST, NotSupported, OptionChain, empty_candles
from ..safety import block_orders

_URL = "https://query1.finance.yahoo.com/v8/finance/chart/{ticker}"
_HEADERS = {"User-Agent": "Mozilla/5.0"}
_INTERVALS = {"1m": "1m", "5m": "5m", "15m": "15m", "1h": "60m", "1d": "1d"}

# Extra tickers that are not tradable underlyings but are used as regime inputs.
_EXTRA = {"INDIAVIX": "^INDIAVIX"}


def yahoo_ticker(symbol: str) -> str:
    return _EXTRA.get(symbol.upper()) or universe.get(symbol).yahoo


class YahooClient:
    name = "yahoo"

    def __init__(self, timeout: int = 20):
        self.timeout = timeout
        self.session = requests.Session()
        self.session.headers.update(_HEADERS)
        # Scans/backtests fetch up to ~12 symbols at once; size the pool so connections are reused.
        adapter = requests.adapters.HTTPAdapter(pool_connections=4, pool_maxsize=24)
        self.session.mount("https://", adapter)

    def login(self) -> None:  # no auth needed
        return None

    def historical(self, symbol: str, interval: str, start: datetime, end: datetime) -> pd.DataFrame:
        if interval not in _INTERVALS:
            raise ValueError(f"Unsupported interval {interval}")
        params = {
            "interval": _INTERVALS[interval],
            "period1": int(pd.Timestamp(start).timestamp()),
            "period2": int(pd.Timestamp(end).timestamp()),
            "includePrePost": "false",
        }
        resp = self.session.get(_URL.format(ticker=yahoo_ticker(symbol)), params=params, timeout=self.timeout)
        resp.raise_for_status()
        result = (resp.json().get("chart") or {}).get("result")
        if not result or not result[0].get("timestamp"):
            return empty_candles()
        r = result[0]
        q = r["indicators"]["quote"][0]
        df = pd.DataFrame(
            {c: q.get(c) for c in CANDLE_COLUMNS},
            index=pd.to_datetime(r["timestamp"], unit="s", utc=True).tz_convert(IST),
        )
        df.index.name = "ts"
        df = df.dropna(subset=["open", "high", "low", "close"])
        df["volume"] = df["volume"].fillna(0)
        if interval == "1d":
            # Daily bars are stamped at market open; normalise to the session date.
            df.index = df.index.normalize()
        return df[~df.index.duplicated(keep="last")].astype(float)

    def quote(self, symbols: list[str]) -> dict[str, float]:
        out = {}
        for s in symbols:
            resp = self.session.get(_URL.format(ticker=yahoo_ticker(s)),
                                    params={"interval": "1d", "range": "1d"}, timeout=self.timeout)
            resp.raise_for_status()
            meta = resp.json()["chart"]["result"][0]["meta"]
            out[s] = float(meta["regularMarketPrice"])
        return out

    def option_chain(self, underlying: str, expiry: Optional[date] = None) -> OptionChain:
        raise NotSupported("Yahoo does not provide NSE option chains")

    # Read-only app: every order action is refused (see src/safety.py). Not configurable.
    place_order = staticmethod(block_orders)
    modify_order = staticmethod(block_orders)
    cancel_order = staticmethod(block_orders)
    exit_position = staticmethod(block_orders)
