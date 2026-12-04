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
    # option chain (NSE end-of-day F&O data; empty before Jul 2024 and for non-F&O symbols)
    "oc_pcr": ("put/call OI ratio minus 1, in the trade's direction", True),
    "oc_pcr_change": ("5-day change in put/call OI ratio, in the trade's direction", True),
    "oc_maxpain": ("price vs max-pain strike, in ATRs, in the trade's direction", True),
    "oc_wall_ahead": ("room to the biggest OI wall in the trade's direction, in ATRs", False),
    "oc_wall_behind": ("distance to the biggest OI wall behind the trade (support for longs), in ATRs", False),
    "oc_iv": ("ATM implied volatility, %", False),
    "oc_iv_rank": ("ATM IV percentile over the last year", False),
    "oc_skew": ("put minus call IV (fear premium), points, in the trade's direction", True),
    "oc_buildup": ("futures build-up: +1 long build-up, +0.5 short covering, -0.5 long unwinding, -1 short build-up; in the trade's direction", True),
    "oc_basis": ("futures premium over spot, %, in the trade's direction", True),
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


OC_COLUMNS = ["pcr_oi", "pcr_change_5d", "max_pain", "call_wall", "put_wall", "atm_iv", "iv_rank", "skew",
              "buildup", "basis_pct"]


def _map_daily_to_bars(daily_df: pd.DataFrame, index: pd.DatetimeIndex, same_day: bool) -> pd.DataFrame:
    """Daily rows -> bars. Daily bars use the same session's row (published that evening, before the next
    day's entry); intraday bars use the previous session's row (today's isn't published until evening)."""
    d = daily_df.copy()
    d.index = pd.DatetimeIndex(d.index).tz_localize(None).normalize() if pd.DatetimeIndex(d.index).tz is None         else pd.DatetimeIndex(d.index).tz_convert(None).normalize()
    d = d[~d.index.duplicated(keep="last")].sort_index()
    if not same_day:
        d = d.shift()
    keys = index.tz_convert(None).normalize() if index.tz is not None else index.normalize()
    allk = keys.unique().union(d.index)
    return d.reindex(allk).ffill(limit=5).reindex(keys).set_axis(index)


def frame_features(df: pd.DataFrame, daily: Optional[pd.DataFrame] = None,
                   vix: Optional[pd.Series] = None, oc: Optional[pd.DataFrame] = None) -> pd.DataFrame:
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
    f["close"] = c

    if vix is not None and len(vix):
        f["vix"] = _prev_session_map(vix, df.index)
        f["vix_change"] = _prev_session_map(vix.pct_change(5) * 100, df.index)
    else:
        f["vix"] = np.nan
        f["vix_change"] = np.nan

    intraday = not (df.index.normalize() == df.index).all()
    if oc is not None and len(oc):
        o = oc.copy()
        # Futures build-up from the day's price move and futures OI change.
        price_up = np.sign(o["spot"].diff())
        oi_up = np.sign(o["fut_oi_chg"])
        o["buildup"] = np.select(
            [(price_up > 0) & (oi_up > 0), (price_up > 0) & (oi_up < 0), (price_up < 0) & (oi_up < 0), (price_up < 0) & (oi_up > 0)],
            [1.0, 0.5, -0.5, -1.0], default=0.0)
        o.loc[price_up.isna() | o["fut_oi_chg"].isna(), "buildup"] = np.nan
        mapped = _map_daily_to_bars(o[[c for c in OC_COLUMNS if c in o.columns]], df.index, same_day=not intraday)
        for col in OC_COLUMNS:
            f["oc_" + col] = mapped[col] if col in mapped else np.nan
    else:
        for col in OC_COLUMNS:
            f["oc_" + col] = np.nan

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


class FeatureArrays:
    """Column arrays of a frame_features() table, so per-signal lookups are plain array reads
    (ff.iloc[i] per signal was a large share of backtest CPU)."""

    def __init__(self, ff: pd.DataFrame):
        self.cols = {c: ff[c].to_numpy(dtype=float) for c in ff.columns}

    def row(self, i: int) -> dict:
        return {c: v[i] for c, v in self.cols.items()}


def signal_features(ff, i: int, direction: int, risk: float, style: str, confluence: int) -> dict:
    """Features for one signal at bar i, oriented so positive = in favour of the trade.
    `ff` is a frame_features() DataFrame or a FeatureArrays built from one."""
    row = ff.row(i) if isinstance(ff, FeatureArrays) else ff.iloc[i].to_dict()
    out = {}
    close = row.get("close", np.nan)
    atr = row.get("atr", np.nan)
    oc_vals = _option_chain_features(row, direction, close, atr)
    for name in feature_names(style):
        if name in oc_vals:
            v = oc_vals[name]
            out[name] = None if v is None or not np.isfinite(v) else round(float(v), 4)
            continue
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


def _option_chain_features(row: pd.Series, d: int, close: float, atr: float) -> dict:
    g = lambda k: row.get("oc_" + k, np.nan)
    ok_atr = atr is not None and np.isfinite(atr) and atr > 0 and np.isfinite(close)
    call_wall, put_wall = g("call_wall"), g("put_wall")
    ahead = (call_wall - close) if d == 1 else (close - put_wall)
    behind = (close - put_wall) if d == 1 else (call_wall - close)
    return {
        "oc_pcr": (g("pcr_oi") - 1) * d,
        "oc_pcr_change": g("pcr_change_5d") * d,
        "oc_maxpain": (close - g("max_pain")) / atr * d if ok_atr else np.nan,
        "oc_wall_ahead": ahead / atr if ok_atr else np.nan,
        "oc_wall_behind": behind / atr if ok_atr else np.nan,
        "oc_iv": g("atm_iv") * 100,
        "oc_iv_rank": g("iv_rank"),
        "oc_skew": g("skew") * 100 * d,
        "oc_buildup": g("buildup") * d,
        "oc_basis": g("basis_pct") * d,
    }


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
