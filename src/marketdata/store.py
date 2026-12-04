"""Local candle cache: one Parquet file per symbol+interval, topped up incrementally."""
from __future__ import annotations

from datetime import datetime, time, timedelta
from pathlib import Path

import pandas as pd

from ..brokers.base import IST, BrokerClient, empty_candles
from .fileio import read_parquet_retry, write_parquet_atomic

ROOT = Path(__file__).resolve().parents[2] / "data" / "candles"

# How far back each interval can usefully go on the free sources.
# What scans and normal backtests read (keeps them fast).
DEFAULT_LOOKBACK = {"1m": 7, "5m": 59, "15m": 59, "1h": 700, "1d": 365 * 6}
# The most history a caller may ask for (research). Intraday is capped by what free sources serve.
HISTORY_MAX = {"1m": 7, "5m": 59, "15m": 59, "1h": 700, "1d": 365 * 30}

MARKET_OPEN = time(9, 15)
MARKET_CLOSE = time(15, 30)


def now_ist() -> pd.Timestamp:
    return pd.Timestamp.now(tz=IST)


def _path(symbol: str, interval: str, source: str = "yahoo") -> Path:
    safe = symbol.upper().replace("&", "_").replace("^", "")
    return ROOT / source / f"{safe}_{interval}.parquet"


def _migrate_flat_cache() -> None:
    """Older versions kept Yahoo candles directly in data/candles; they now live in data/candles/yahoo."""
    if ROOT.exists():
        flat = list(ROOT.glob("*.parquet"))
        if flat:
            (ROOT / "yahoo").mkdir(parents=True, exist_ok=True)
            for f in flat:
                target = ROOT / "yahoo" / f.name
                if not target.exists():
                    f.rename(target)


_migrate_flat_cache()


def load_cached(symbol: str, interval: str, source: str = "yahoo") -> pd.DataFrame:
    p = _path(symbol, interval, source)
    if not p.exists():
        return empty_candles()
    df = read_parquet_retry(p)
    if df.index.tz is None:
        df.index = df.index.tz_localize(IST)
    return df


class CandleStore:
    def __init__(self, broker: BrokerClient):
        self.broker = broker

    def get(self, symbol: str, interval: str, days: int | None = None, refresh: bool = True) -> pd.DataFrame:
        """Return candles for the last `days` days, fetching only what the cache is missing."""
        days = days or DEFAULT_LOOKBACK[interval]
        end = now_ist()
        start = end - timedelta(days=min(days, HISTORY_MAX[interval]))
        cached = load_cached(symbol, interval, self.broker.name)

        if refresh:
            fetch_from = start
            if not cached.empty and cached.index[0] <= start + timedelta(days=3):
                # Re-fetch the last cached bar too, since it may have been an incomplete live bar.
                fetch_from = cached.index[-1] - (timedelta(days=1) if interval == "1d" else timedelta(minutes=30))
            fresh = self.broker.historical(symbol, interval, fetch_from.to_pydatetime(), end.to_pydatetime())
            if not fresh.empty:
                cached = fresh if cached.empty else pd.concat([cached, fresh])
                cached = cached[~cached.index.duplicated(keep="last")].sort_index()
                path = _path(symbol, interval, self.broker.name)
                write_parquet_atomic(cached, path)

        return cached[cached.index >= start]


def drop_incomplete_bar(df: pd.DataFrame, interval: str) -> pd.DataFrame:
    """Signals must only use closed bars. Drop the last bar if it is still forming."""
    if df.empty:
        return df
    now = now_ist()
    last = df.index[-1]
    if interval == "1d":
        if last.date() == now.date() and now.time() < MARKET_CLOSE:
            return df.iloc[:-1]
        return df
    minutes = {"1m": 1, "5m": 5, "15m": 15, "1h": 60}[interval]
    if last + timedelta(minutes=minutes) > now:
        return df.iloc[:-1]
    return df


def backfill_daily(broker: BrokerClient, symbols: list[str], years: int = 30, workers: int = 8) -> dict[str, str]:
    """Fetch as much daily history as the source has (up to `years`) into the cache.
    Returns symbol -> first cached date (or an error message)."""
    from concurrent.futures import ThreadPoolExecutor
    store = CandleStore(broker)

    def one(sym: str) -> tuple[str, str]:
        try:
            df = store.get(sym, "1d", days=365 * years)
            return sym, df.index[0].date().isoformat() if len(df) else "no data"
        except Exception as e:  # keep going for the other symbols
            return sym, f"error: {e}"

    with ThreadPoolExecutor(max_workers=workers) as ex:
        return dict(ex.map(one, symbols))
