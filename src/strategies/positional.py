"""Daily-timeframe setups held for roughly 2-10 sessions (positional option buying)."""
from __future__ import annotations

import numpy as np
import pandas as pd

from .. import indicators as ind
from .base import LONG, SHORT, Signal, Strategy, clamp_stop


class EmaPullback(Strategy):
    name = "ema_pullback"
    style = "positional"
    interval = "1d"
    description = "Trend pullback to the 20 EMA while 20 > 50 EMA and the 50 EMA is rising/falling."

    def generate(self, df: pd.DataFrame, symbol: str) -> list[Signal]:
        c, h, l = df["close"], df["high"], df["low"]
        e20, e50 = ind.ema(c, 20), ind.ema(c, 50)
        r = ind.rsi(c)
        a = ind.atr(df)
        up = (e20 > e50) & (e50 > e50.shift(5)) & (l <= e20 * 1.003) & (c > e20) & r.between(40, 65)
        dn = (e20 < e50) & (e50 < e50.shift(5)) & (h >= e20 * 0.997) & (c < e20) & r.between(35, 60)
        out = []
        for i in np.flatnonzero(up.to_numpy()):
            stop = clamp_stop(h.iloc[i], l.iloc[max(0, i - 2): i + 1].min() - 0.1 * a.iloc[i], a.iloc[i], LONG)
            s = self._signal(df, i, symbol, LONG, h.iloc[i], stop,
                             [f"Uptrend: 20 EMA {e20.iloc[i]:.1f} > 50 EMA {e50.iloc[i]:.1f}, 50 EMA rising",
                              f"Pulled back to 20 EMA and closed above it (RSI {r.iloc[i]:.0f})"],
                             valid_bars=2, max_hold_bars=10)
            if s:
                out.append(s)
        for i in np.flatnonzero(dn.to_numpy()):
            stop = clamp_stop(l.iloc[i], h.iloc[max(0, i - 2): i + 1].max() + 0.1 * a.iloc[i], a.iloc[i], SHORT)
            s = self._signal(df, i, symbol, SHORT, l.iloc[i], stop,
                             [f"Downtrend: 20 EMA {e20.iloc[i]:.1f} < 50 EMA {e50.iloc[i]:.1f}, 50 EMA falling",
                              f"Rallied to 20 EMA and closed below it (RSI {r.iloc[i]:.0f})"],
                             valid_bars=2, max_hold_bars=10)
            if s:
                out.append(s)
        return out


class BollingerSqueeze(Strategy):
    name = "bb_squeeze_breakout"
    style = "positional"
    interval = "1d"
    description = "Breakout from a Bollinger Band squeeze (bandwidth in the lowest 20% of the last 120 days)."
    min_bars = 140

    def generate(self, df: pd.DataFrame, symbol: str) -> list[Signal]:
        c = df["close"]
        bb = ind.bollinger(c)
        a = ind.atr(df)
        pct = bb["bandwidth"].rolling(120, min_periods=120).rank(pct=True)
        squeezed = (pct <= 0.2).rolling(5).max().astype(bool)
        up = squeezed & (c > bb["upper"]) & (c.shift() <= bb["upper"].shift())
        dn = squeezed & (c < bb["lower"]) & (c.shift() >= bb["lower"].shift())
        out = []
        for mask, d in ((up, LONG), (dn, SHORT)):
            for i in np.flatnonzero(mask.fillna(False).to_numpy()):
                entry = df["high"].iloc[i] if d == LONG else df["low"].iloc[i]
                stop = clamp_stop(entry, bb["mid"].iloc[i], a.iloc[i], d, hi=2.0)
                s = self._signal(df, i, symbol, d, entry, stop,
                                 [f"Bollinger bandwidth was in the bottom 20% of 120 days (volatility squeeze)",
                                  f"Closed {'above upper' if d == LONG else 'below lower'} band: expansion likely"],
                                 valid_bars=2, max_hold_bars=10, t2_r=2.5)
                if s:
                    out.append(s)
        return out


class DonchianBreakout(Strategy):
    name = "donchian_breakout"
    style = "positional"
    interval = "1d"
    description = "Close beyond the 20-day high/low with ADX rising and price on the right side of the 50 EMA."

    def generate(self, df: pd.DataFrame, symbol: str) -> list[Signal]:
        c = df["close"]
        dc = ind.donchian(df, 20)
        dc10 = ind.donchian(df, 10)
        a = ind.atr(df)
        ax = ind.adx(df)["adx"]
        e50 = ind.ema(c, 50)
        rising = ax > ax.shift(3)
        up = (c > dc["upper"]) & (c > e50) & rising & (ax > 18)
        dn = (c < dc["lower"]) & (c < e50) & rising & (ax > 18)
        out = []
        for mask, d in ((up, LONG), (dn, SHORT)):
            for i in np.flatnonzero(mask.fillna(False).to_numpy()):
                entry = c.iloc[i]
                ref = dc10["lower"].iloc[i] if d == LONG else dc10["upper"].iloc[i]
                stop = clamp_stop(entry, ref if np.isfinite(ref) else entry - d * 2 * a.iloc[i], a.iloc[i], d, hi=2.0)
                s = self._signal(df, i, symbol, d, entry, stop,
                                 [f"Closed {'above 20-day high' if d == LONG else 'below 20-day low'}",
                                  f"ADX {ax.iloc[i]:.0f} and rising: trend strengthening"],
                                 entry_type="market", valid_bars=1, max_hold_bars=10, t2_r=2.5)
                if s:
                    out.append(s)
        return out


class Rsi2Reversion(Strategy):
    name = "rsi2_reversion"
    style = "positional"
    interval = "1d"
    description = "Short-term mean reversion: RSI(2) extreme against the 200-day trend direction."
    min_bars = 210

    def generate(self, df: pd.DataFrame, symbol: str) -> list[Signal]:
        c = df["close"]
        r2 = ind.rsi(c, 2)
        s200 = ind.sma(c, 200)
        a = ind.atr(df)
        up = (c > s200) & (r2 < 10)
        dn = (c < s200) & (r2 > 90)
        out = []
        for mask, d in ((up, LONG), (dn, SHORT)):
            for i in np.flatnonzero(mask.fillna(False).to_numpy()):
                entry = c.iloc[i]
                s = self._signal(df, i, symbol, d, entry, entry - d * 2 * a.iloc[i],
                                 [f"Above 200 SMA (long-term uptrend)" if d == LONG else "Below 200 SMA (long-term downtrend)",
                                  f"RSI(2) = {r2.iloc[i]:.0f}: short-term {'oversold' if d == LONG else 'overbought'}"],
                                 entry_type="market", valid_bars=1, max_hold_bars=5, t1_r=0.75, t2_r=1.5)
                if s:
                    out.append(s)
        return out


POSITIONAL = [EmaPullback(), BollingerSqueeze(), DonchianBreakout(), Rsi2Reversion()]
