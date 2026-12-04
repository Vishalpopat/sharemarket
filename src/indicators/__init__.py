"""Causal technical indicators in plain pandas.

Every function uses only past and current bars (rolling/ewm, no centred windows, no shift(-n)),
so the same code is safe for both backtests and live scans.
Inputs are DataFrames with lowercase open/high/low/close/volume columns.
"""
from __future__ import annotations

import numpy as np
import pandas as pd


def sma(s: pd.Series, n: int) -> pd.Series:
    return s.rolling(n, min_periods=n).mean()


def ema(s: pd.Series, n: int) -> pd.Series:
    return s.ewm(span=n, adjust=False, min_periods=n).mean()


def wilder(s: pd.Series, n: int) -> pd.Series:
    return s.ewm(alpha=1 / n, adjust=False, min_periods=n).mean()


def rsi(close: pd.Series, n: int = 14) -> pd.Series:
    d = close.diff()
    gain = wilder(d.clip(lower=0), n)
    loss = wilder(-d.clip(upper=0), n)
    rs = gain / loss.replace(0, np.nan)
    out = 100 - 100 / (1 + rs)
    return out.where(loss != 0, 100.0).where(gain.notna())


def macd(close: pd.Series, fast: int = 12, slow: int = 26, signal: int = 9) -> pd.DataFrame:
    line = ema(close, fast) - ema(close, slow)
    sig = line.ewm(span=signal, adjust=False, min_periods=signal).mean()
    return pd.DataFrame({"macd": line, "signal": sig, "hist": line - sig})


def true_range(df: pd.DataFrame) -> pd.Series:
    pc = df["close"].shift()
    return pd.concat([df["high"] - df["low"], (df["high"] - pc).abs(), (df["low"] - pc).abs()], axis=1).max(axis=1)


def atr(df: pd.DataFrame, n: int = 14) -> pd.Series:
    return wilder(true_range(df), n)


def bollinger(close: pd.Series, n: int = 20, k: float = 2.0) -> pd.DataFrame:
    mid = sma(close, n)
    sd = close.rolling(n, min_periods=n).std(ddof=0)
    up, lo = mid + k * sd, mid - k * sd
    return pd.DataFrame({"mid": mid, "upper": up, "lower": lo, "bandwidth": (up - lo) / mid})


def adx(df: pd.DataFrame, n: int = 14) -> pd.DataFrame:
    up = df["high"].diff()
    down = -df["low"].diff()
    plus_dm = pd.Series(np.where((up > down) & (up > 0), up, 0.0), index=df.index)
    minus_dm = pd.Series(np.where((down > up) & (down > 0), down, 0.0), index=df.index)
    tr = wilder(true_range(df), n)
    plus_di = 100 * wilder(plus_dm, n) / tr
    minus_di = 100 * wilder(minus_dm, n) / tr
    dx = 100 * (plus_di - minus_di).abs() / (plus_di + minus_di).replace(0, np.nan)
    return pd.DataFrame({"adx": wilder(dx, n), "plus_di": plus_di, "minus_di": minus_di})


def supertrend(df: pd.DataFrame, n: int = 10, mult: float = 3.0) -> pd.DataFrame:
    """Returns the supertrend line and direction (+1 up, -1 down)."""
    a = atr(df, n).to_numpy()
    hl2 = ((df["high"] + df["low"]) / 2).to_numpy()
    close = df["close"].to_numpy()
    upper_basic, lower_basic = hl2 + mult * a, hl2 - mult * a
    length = len(df)
    upper, lower = np.full(length, np.nan), np.full(length, np.nan)
    direction = np.zeros(length)
    line = np.full(length, np.nan)
    for i in range(length):
        if np.isnan(a[i]):
            continue
        if i == 0 or np.isnan(upper[i - 1]):
            upper[i], lower[i], direction[i] = upper_basic[i], lower_basic[i], 1
        else:
            upper[i] = upper_basic[i] if (upper_basic[i] < upper[i - 1] or close[i - 1] > upper[i - 1]) else upper[i - 1]
            lower[i] = lower_basic[i] if (lower_basic[i] > lower[i - 1] or close[i - 1] < lower[i - 1]) else lower[i - 1]
            if direction[i - 1] == 1:
                direction[i] = -1 if close[i] < lower[i] else 1
            else:
                direction[i] = 1 if close[i] > upper[i] else -1
        line[i] = lower[i] if direction[i] == 1 else upper[i]
    return pd.DataFrame({"supertrend": line, "direction": direction}, index=df.index)


def _session_key(index: pd.DatetimeIndex) -> pd.Series:
    return pd.Series(index.date, index=index)


def vwap(df: pd.DataFrame) -> pd.Series:
    """Session VWAP that resets every trading day (intraday data only)."""
    tp = (df["high"] + df["low"] + df["close"]) / 3
    vol = df["volume"].where(df["volume"] > 0, 1.0)  # index candles have no volume -> TWAP
    key = _session_key(df.index)
    return (tp * vol).groupby(key).cumsum() / vol.groupby(key).cumsum()


def obv(df: pd.DataFrame) -> pd.Series:
    return (np.sign(df["close"].diff()).fillna(0) * df["volume"]).cumsum()


def donchian(df: pd.DataFrame, n: int = 20) -> pd.DataFrame:
    """Channel of the previous n bars (excludes the current bar, so a close above `upper` is a breakout)."""
    return pd.DataFrame({
        "upper": df["high"].rolling(n, min_periods=n).max().shift(),
        "lower": df["low"].rolling(n, min_periods=n).min().shift(),
    })


def opening_range(df: pd.DataFrame, minutes: int = 15) -> pd.DataFrame:
    """High/low of the first `minutes` of each session, known only once that window has closed."""
    key = _session_key(df.index)
    session_start = df.index.normalize() + pd.Timedelta(hours=9, minutes=15)
    in_range = df.index < session_start + pd.Timedelta(minutes=minutes)
    hi = df["high"].where(in_range).groupby(key).transform("max")
    lo = df["low"].where(in_range).groupby(key).transform("min")
    known = ~in_range
    return pd.DataFrame({"or_high": hi.where(known), "or_low": lo.where(known)})


def prev_day_levels(df: pd.DataFrame) -> pd.DataFrame:
    """Previous session's high/low/close plus classic pivot and CPR, mapped onto intraday bars."""
    key = _session_key(df.index)
    daily = df.groupby(key).agg(high=("high", "max"), low=("low", "min"), close=("close", "last")).shift()
    pivot = (daily["high"] + daily["low"] + daily["close"]) / 3
    bc = (daily["high"] + daily["low"]) / 2
    tc = 2 * pivot - bc
    levels = pd.DataFrame({
        "pdh": daily["high"], "pdl": daily["low"], "pdc": daily["close"], "pivot": pivot,
        "cpr_top": np.maximum(tc, bc), "cpr_bottom": np.minimum(tc, bc),
        "r1": 2 * pivot - daily["low"], "s1": 2 * pivot - daily["high"],
    })
    return levels.reindex(key.values).set_axis(df.index)


def swing_low(df: pd.DataFrame, n: int = 5) -> pd.Series:
    return df["low"].rolling(n, min_periods=n).min()


def swing_high(df: pd.DataFrame, n: int = 5) -> pd.Series:
    return df["high"].rolling(n, min_periods=n).max()
