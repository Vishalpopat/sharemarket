"""Daily setups that held up in both decades of our NSE research (see data/research/*.json).

- NR7 + Bollinger squeeze breakout: indices and stocks positive in both 2006-15 and 2016-26.
- Turn of the month: long into month-end flows; confirmed in Indian studies and our data.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from .. import indicators as ind
from .base import LONG, SHORT, Signal, Strategy, clamp_stop


class Nr7SqueezeBreakout(Strategy):
    name = "nr7_squeeze_breakout"
    style = "positional"
    interval = "1d"
    description = ("Narrowest range of 7 days during a Bollinger squeeze (bandwidth in lowest 15% of 120 days); "
                   "trade the next day's close beyond that day's range, 2R target, 3 days.")
    min_bars = 140

    def generate(self, df: pd.DataFrame, symbol: str) -> list[Signal]:
        h, l, c = df["high"], df["low"], df["close"]
        rng = h - l
        bw_pct = ind.bollinger(c)["bandwidth"].rolling(120, min_periods=60).rank(pct=True)
        setup = ((rng <= rng.rolling(7).min()) & (bw_pct <= 0.15)).to_numpy()
        a = ind.atr(df)
        H, L, C = h.to_numpy(), l.to_numpy(), c.to_numpy()
        out = []
        for i in np.flatnonzero(setup[:-1]):
            j = i + 1  # breakout day: its close decides the side
            if C[j] > H[i]:
                d, ref, why = LONG, L[i], f"closed above the NR7 high {H[i]:.1f}"
            elif C[j] < L[i]:
                d, ref, why = SHORT, H[i], f"closed below the NR7 low {L[i]:.1f}"
            else:
                continue
            stop = clamp_stop(C[j], ref, a.iloc[j], d, lo=0.5, hi=2.0)
            s = self._signal(df, j, symbol, d, C[j], stop,
                             [f"Volatility squeeze: day {df.index[i].date()} was the narrowest range of 7 days "
                              f"with Bollinger bandwidth in its lowest 15% of 120 days", f"Breakout: {why}"],
                             entry_type="market", valid_bars=1, max_hold_bars=3, t1_r=1.0, t2_r=2.0)
            if s:
                out.append(s)
        return out


class TurnOfMonth(Strategy):
    name = "turn_of_month"
    style = "positional"
    interval = "1d"
    description = ("Long into the turn of the month: signal 3 weekdays before month-end, enter next open, "
                   "hold into the first days of the new month (month-end SIP / institutional flows).")
    min_bars = 60

    def generate(self, df: pd.DataFrame, symbol: str) -> list[Signal]:
        idx = df.index
        dates = np.array([t.date() for t in idx], dtype="datetime64[D]")
        month_end = (idx + pd.offsets.MonthEnd(0)).normalize()
        ends = np.array([t.date() for t in month_end], dtype="datetime64[D]")
        # weekdays strictly after this bar up to and including the last calendar day of the month
        left = np.busday_count(dates + 1, ends + 1)
        a = ind.atr(df)
        c = df["close"].to_numpy()
        out = []
        for i in np.flatnonzero(left == 2):
            stop = clamp_stop(c[i], c[i] - 1.5 * a.iloc[i], a.iloc[i], LONG, lo=1.0, hi=1.5)
            s = self._signal(df, i, symbol, LONG, c[i], stop,
                             ["Turn of the month: the last trading days of a month and the first days of the next "
                              "have historically been the strongest (Indian studies 1994-2023; our NSE data both decades)"],
                             entry_type="market", valid_bars=1, max_hold_bars=5, t1_r=1.0, t2_r=2.0)
            if s:
                out.append(s)
        return out


PROVEN = [Nr7SqueezeBreakout(), TurnOfMonth()]
