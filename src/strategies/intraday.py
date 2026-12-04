"""5-minute intraday setups for same-day option buying. All positions are closed by 15:15."""
from __future__ import annotations

from datetime import time

import numpy as np
import pandas as pd

from .. import indicators as ind
from .base import LONG, SHORT, Signal, Strategy, clamp_stop

NO_NEW_ENTRY_AFTER = time(14, 30)


def _window(df: pd.DataFrame, start: time = time(9, 30), end: time = NO_NEW_ENTRY_AFTER) -> np.ndarray:
    t = df.index.time
    return np.array([(start <= x <= end) for x in t])


def _first_per_day(df: pd.DataFrame, mask: pd.Series) -> np.ndarray:
    """Indices of the first True bar of each session (one trade per setup, direction and day)."""
    m = mask.fillna(False).astype(bool)
    first = m & ~m.groupby(df.index.date).cumsum().gt(1)
    return np.flatnonzero(first.to_numpy())


class OpeningRangeBreakout(Strategy):
    name = "orb_vwap"
    style = "intraday"
    interval = "5m"
    description = "Close beyond the 15-minute opening range, on the right side of VWAP."
    min_bars = 100

    def generate(self, df: pd.DataFrame, symbol: str) -> list[Signal]:
        c = df["close"]
        orr = ind.opening_range(df, 15)
        vw = ind.vwap(df)
        a = ind.atr(df)
        win = _window(df)
        up = (c > orr["or_high"]) & (c > vw) & win
        dn = (c < orr["or_low"]) & (c < vw) & win
        out = []
        for mask, d in ((up, LONG), (dn, SHORT)):
            for i in _first_per_day(df, mask):
                entry = c.iloc[i]
                mid = (orr["or_high"].iloc[i] + orr["or_low"].iloc[i]) / 2
                s = self._signal(df, i, symbol, d, entry, clamp_stop(entry, mid, a.iloc[i], d, 0.8, 2.0),
                                 [f"Broke the 15-min opening range {'high' if d == LONG else 'low'} "
                                  f"({orr['or_high'].iloc[i] if d == LONG else orr['or_low'].iloc[i]:.1f})",
                                  f"Price {'above' if d == LONG else 'below'} VWAP {vw.iloc[i]:.1f}"],
                                 entry_type="market", valid_bars=1, max_hold_bars=75, t1_r=1.0, t2_r=2.0)
                if s:
                    out.append(s)
        return out


class VwapPullback(Strategy):
    name = "vwap_pullback"
    style = "intraday"
    interval = "5m"
    description = "In an intraday trend (EMA 20 vs 50), price tests VWAP and rejects it."
    min_bars = 100

    def generate(self, df: pd.DataFrame, symbol: str) -> list[Signal]:
        c, h, l, o = df["close"], df["high"], df["low"], df["open"]
        vw = ind.vwap(df)
        e20, e50 = ind.ema(c, 20), ind.ema(c, 50)
        a = ind.atr(df)
        win = _window(df, time(9, 45))
        up = (e20 > e50) & (l <= vw) & (c > vw) & (c > o) & win
        dn = (e20 < e50) & (h >= vw) & (c < vw) & (c < o) & win
        out = []
        for mask, d in ((up, LONG), (dn, SHORT)):
            for i in _first_per_day(df, mask):
                entry = h.iloc[i] if d == LONG else l.iloc[i]
                ref = (min(l.iloc[i], vw.iloc[i]) if d == LONG else max(h.iloc[i], vw.iloc[i])) - d * 0.2 * a.iloc[i]
                s = self._signal(df, i, symbol, d, entry, clamp_stop(entry, ref, a.iloc[i], d, 0.8, 2.0),
                                 [f"Intraday trend {'up' if d == LONG else 'down'} (EMA20 {'>' if d == LONG else '<'} EMA50)",
                                  f"Tested VWAP {vw.iloc[i]:.1f} and closed {'above' if d == LONG else 'below'} it"],
                                 valid_bars=3, max_hold_bars=75)
                if s:
                    out.append(s)
        return out


class SupertrendTrend(Strategy):
    name = "supertrend_ema"
    style = "intraday"
    interval = "5m"
    description = "Supertrend(10,3) flips in the direction of the 50 EMA with ADX above 20."
    min_bars = 100

    def generate(self, df: pd.DataFrame, symbol: str) -> list[Signal]:
        c = df["close"]
        st = ind.supertrend(df, 10, 3.0)
        e50 = ind.ema(c, 50)
        ax = ind.adx(df)["adx"]
        a = ind.atr(df)
        win = _window(df, time(9, 45))
        flip_up = (st["direction"] == 1) & (st["direction"].shift() == -1)
        flip_dn = (st["direction"] == -1) & (st["direction"].shift() == 1)
        up = flip_up & (c > e50) & (ax > 20) & win
        dn = flip_dn & (c < e50) & (ax > 20) & win
        out = []
        for mask, d in ((up, LONG), (dn, SHORT)):
            for i in _first_per_day(df, mask):
                entry = c.iloc[i]
                s = self._signal(df, i, symbol, d, entry,
                                 clamp_stop(entry, st["supertrend"].iloc[i], a.iloc[i], d, 0.8, 2.5),
                                 [f"Supertrend turned {'bullish' if d == LONG else 'bearish'}",
                                  f"Price {'above' if d == LONG else 'below'} 50 EMA, ADX {ax.iloc[i]:.0f}"],
                                 entry_type="market", valid_bars=1, max_hold_bars=75)
                if s:
                    out.append(s)
        return out


class CprBreakout(Strategy):
    name = "cpr_breakout"
    style = "intraday"
    interval = "5m"
    description = "Narrow Central Pivot Range day (trending-day tell) and a close beyond the previous day's high/low."
    min_bars = 150

    def generate(self, df: pd.DataFrame, symbol: str) -> list[Signal]:
        c = df["close"]
        lv = ind.prev_day_levels(df)
        a = ind.atr(df)
        narrow = (lv["cpr_top"] - lv["cpr_bottom"]) / lv["pivot"] < 0.0025
        win = _window(df)
        up = narrow & (c > lv["pdh"]) & (c > lv["cpr_top"]) & win
        dn = narrow & (c < lv["pdl"]) & (c < lv["cpr_bottom"]) & win
        out = []
        for mask, d in ((up, LONG), (dn, SHORT)):
            for i in _first_per_day(df, mask):
                entry = c.iloc[i]
                ref = lv["pdh"].iloc[i] if d == LONG else lv["pdl"].iloc[i]
                s = self._signal(df, i, symbol, d, entry, clamp_stop(entry, ref - d * 0.3 * a.iloc[i], a.iloc[i], d, 0.8, 2.0),
                                 [f"Narrow CPR ({(lv['cpr_top'].iloc[i] - lv['cpr_bottom'].iloc[i]):.1f} pts): trending-day setup",
                                  f"Closed {'above previous-day high' if d == LONG else 'below previous-day low'} "
                                  f"{ref:.1f}"],
                                 entry_type="market", valid_bars=1, max_hold_bars=75, t2_r=2.5)
                if s:
                    out.append(s)
        return out


INTRADAY = [OpeningRangeBreakout(), VwapPullback(), SupertrendTrend(), CprBreakout()]
