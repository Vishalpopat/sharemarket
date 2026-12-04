"""Indicator features describing the market at the moment a signal fires.

Computed once per (symbol, interval) frame, vectorised and causal (only closed bars up to the signal),
then oriented by the trade direction so that "with the trade" is always positive. For example
`trend_ema50` is +2 when a long signal is 2 ATRs above its 50 EMA, and also +2 when a short signal
is 2 ATRs below it. That lets one model learn from longs and shorts together.
"""
from __future__ import annotations

from typing import Optional

import numpy as np
import pandas as pd

from . import indicators as ind

# name -> (human label, oriented by direction?)
FEATURES: dict[str, tuple[str, bool]] = {
    "rsi": ("RSI(14) in the trade's direction (above 0 = momentum with the trade)", True),
    "adx": ("ADX(14): trend strength", False),
    "di_spread": ("+DI minus -DI in the trade's direction", True),
    "trend_ema20": ("distance from 20 EMA, in ATRs", True),
    "trend_ema50": ("distance from 50 EMA, in ATRs", True),
    "trend_ema200": ("distance from 200 EMA, in ATRs", True),
    "ema_slope": ("20 EMA slope over 5 bars, in ATRs", True),
    "atr_pct": ("ATR as % of price (volatility level)", False),
    "atr_expansion": ("ATR(14) / ATR(50): volatility expanding (>1) or contracting", False),
    "squeeze_pct": ("Bollinger bandwidth percentile over 120 bars (low = squeeze)", False),
    "volume_ratio": ("volume vs 20-bar average", False),
    "mom_5": ("5-bar move in the trade's direction, in ATRs", True),
    "mom_20": ("20-bar move in the trade's direction, in ATRs", True),
    "range_pos": ("position in 252-bar high-low range, toward the trade's direction", True),
    "stop_atr": ("stop distance in ATRs", False),
    "vix": ("India VIX (previous close)", False),
    "vix_change": ("India VIX 5-day change, %", False),
    "confluence": ("other strategies signalling the same way in the last 3 bars", False),
    # intraday only
    "minutes_open": ("minutes since 09:15", False),
    "gap": ("today's opening gap in the trade's direction, %", True),
    "htf_trend": ("daily close vs daily 20 EMA, in daily ATRs, in the trade's direction (yesterday)", True),
    "htf_rsi": ("daily RSI(14) in the trade's direction (yesterday)", True),
}

DAILY_FEATURES = [f for f in FEATURES if f not in ("minutes_open", "gap", "htf_trend", "htf_rsi")]
INTRADAY_FEATURES = [f for f in FEATURES if f != "trend_ema200"]


def feature_names(style: str) -> list[str]:
    return INTRADAY_FEATURES if style == "intraday" else DAILY_FEATURES


def _prev_session_map(values: pd.Series, index: pd.DatetimeIndex) -> np.ndarray:
    """Map a daily series onto bars using the previous session's value (known before the bar)."""
    v = values.copy()
    v.index = v.index.normalize()
    v = v[~v.index.duplicated(keep="last")].sort_index().shift()
    dates = index.normalize()
    return v.reindex(dates.unique().union(v.index)).ffill().reindex(dates).to_numpy()


def frame_features(df: pd.DataFrame, daily: Optional[pd.DataFrame] = None,
                   vix: Optional[pd.Series] = None) -> pd.DataFrame:
    """Raw (direction-neutral) per-bar features. Orient them per signal with `signal_features`."""
    c = df["close"]
    a = ind.atr(df).replace(0, np.nan)
    e20, e50, e200 = ind.ema(c, 20), ind.ema(c, 50), ind.ema(c, 200)
    ax = ind.adx(df)
    bb = ind.bollinger(c)
    vol = df["volume"].where(df["volume"] > 0)
    hi, lo = df["high"].rolling(252, min_periods=60).max(), df["low"].rolling(252, min_periods=60).min()
    f = pd.DataFrame(index=df.index)
    f["rsi"] = ind.rsi(c) - 50
    f["adx"] = ax["adx"]
    f["di_spread"] = ax["plus_di"] - ax["minus_di"]
    f["trend_ema20"] = (c - e20) / a
    f["trend_ema50"] = (c - e50) / a
    f["trend_ema200"] = (c - e200) / a
    f["ema_slope"] = (e20 - e20.shift(5)) / a
    f["atr_pct"] = a / c * 100
    f["atr_expansion"] = a / ind.atr(df, 50)
    f["squeeze_pct"] = bb["bandwidth"].rolling(120, min_periods=60).rank(pct=True)
    f["volume_ratio"] = vol / vol.rolling(20, min_periods=10).mean()
    f["mom_5"] = (c - c.shift(5)) / a
    f["mom_20"] = (c - c.shift(20)) / a
    f["range_pos"] = (c - lo) / (hi - lo).replace(0, np.nan) - 0.5
    f["atr"] = a

    if vix is not None and len(vix):
        f["vix"] = _prev_session_map(vix, df.index)
        f["vix_change"] = _prev_session_map(vix.pct_change(5) * 100, df.index)
    else:
        f["vix"] = np.nan
        f["vix_change"] = np.nan

    intraday = not (df.index.normalize() == df.index).all()
    if intraday:
        t = df.index
        f["minutes_open"] = (t.hour * 60 + t.minute) - (9 * 60 + 15)
        session = pd.Series(t.date, index=t)
        day_open = df["open"].groupby(session).transform("first")
        prev_close = df["close"].groupby(session).transform("last").groupby(session).first().shift()
        f["gap"] = (day_open / session.map(prev_close) - 1) * 100
        if daily is not None and len(daily) > 30:
            da = ind.atr(daily).replace(0, np.nan)
            f["htf_trend"] = _prev_session_map((daily["close"] - ind.ema(daily["close"], 20)) / da, df.index)
            f["htf_rsi"] = _prev_session_map(ind.rsi(daily["close"]) - 50, df.index)
        else:
            f["htf_trend"] = np.nan
            f["htf_rsi"] = np.nan
    return f


def signal_features(ff: pd.DataFrame, i: int, direction: int, risk: float, style: str, confluence: int) -> dict:
    """Features for one signal at bar i, oriented so positive = in favour of the trade."""
    row = ff.iloc[i]
    out = {}
    for name in feature_names(style):
        if name == "stop_atr":
            atr = row.get("atr")
            v = risk / atr if atr and np.isfinite(atr) and atr > 0 else np.nan
        elif name == "confluence":
            v = confluence
        else:
            v = row.get(name, np.nan)
            if FEATURES[name][1] and v is not None and np.isfinite(v):
                v = v * direction
        out[name] = None if v is None or not np.isfinite(v) else round(float(v), 4)
    return out


def confluence_counts(signals_by_strategy: dict[str, list], window: int = 3) -> dict[tuple[str, int], int]:
    """For each (strategy, bar_index): how many OTHER strategies signalled the same direction within
    the last `window` bars (inclusive). Only past/current bars count, so it's lookahead-free."""
    marks: dict[int, list[tuple[int, str]]] = {}
    for name, sigs in signals_by_strategy.items():
        for s in sigs:
            marks.setdefault(s.direction, []).append((s.bar_index, name))
    out = {}
    for name, sigs in signals_by_strategy.items():
        for s in sigs:
            others = {n for (b, n) in marks.get(s.direction, []) if n != name and s.bar_index - window <= b <= s.bar_index}
            out[(name, s.bar_index)] = len(others)
    return out
