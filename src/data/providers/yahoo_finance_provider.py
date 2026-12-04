"""Legacy provider used by the original CLI (main.py). Wraps the new Yahoo client and returns the
capitalised OHLCV columns the legacy services expect."""
from __future__ import annotations

from datetime import datetime, timedelta

import pandas as pd

from ...brokers.yahoo import YahooClient

_PERIOD_DAYS = {"1d": 1, "5d": 5, "1mo": 31, "3mo": 92, "6mo": 183, "1y": 366, "2y": 731, "5y": 1827}
_TF = {"1d": "1d", "1h": "1h", "60m": "1h", "15m": "15m", "5m": "5m"}


class YahooFinanceProvider:
    def __init__(self):
        self.client = YahooClient()

    def get_stock_data(self, symbol: str, timeframe: str = "1d", period: str = "1y") -> pd.DataFrame:
        sym = symbol.upper().removesuffix(".NS")
        interval = _TF.get(timeframe, "1d")
        days = _PERIOD_DAYS.get(period, 366)
        if interval in ("5m", "15m"):
            days = min(days, 59)
        end = datetime.now()
        try:
            df = self.client.historical(sym, interval, end - timedelta(days=days), end)
        except Exception:
            return pd.DataFrame()
        return df.rename(columns=str.capitalize)
