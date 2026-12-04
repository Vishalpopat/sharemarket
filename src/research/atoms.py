"""Atomic conditions ("atoms") evaluated at each daily close. Rules are AND-combinations of atoms.

Every atom uses only information available at that day's close (option-chain data is that day's NSE
end-of-day file, published the same evening), so a rule that fires on day t is traded at t+1's open.
Each atom has a readable phrase used to describe discovered rules in plain English.
"""
from __future__ import annotations

from datetime import date, timedelta
from typing import Optional

import numpy as np
import pandas as pd

from .. import indicators as ind

# key -> phrase. Order here is the order rules are printed in.
ATOMS: dict[str, str] = {
    # trend / moving averages
    "above_ema21": "close above 21 EMA", "below_ema21": "close below 21 EMA",
    "ema21_rising": "21 EMA rising", "ema21_falling": "21 EMA falling",
    "above_ema50": "close above 50 EMA", "below_ema50": "close below 50 EMA",
    "above_ema200": "close above 200 EMA", "below_ema200": "close below 200 EMA",
    "stack_up": "21 > 50 > 200 EMA (uptrend stack)", "stack_down": "21 < 50 < 200 EMA (downtrend stack)",
    "touch21_hold": "dipped to 21 EMA and closed above it", "touch21_reject": "rallied to 21 EMA and closed below it",
    "touch50_hold": "dipped to 50 EMA and closed above it", "touch50_reject": "rallied to 50 EMA and closed below it",
    # momentum
    "rsi_lt30": "RSI(14) below 30", "rsi_30_45": "RSI(14) 30-45", "rsi_45_55": "RSI(14) 45-55",
    "rsi_55_70": "RSI(14) 55-70", "rsi_gt70": "RSI(14) above 70",
    "rsi2_lt10": "RSI(2) below 10", "rsi2_gt90": "RSI(2) above 90",
    "adx_gt25": "ADX above 25 (strong trend)", "adx_lt20": "ADX below 20 (no trend)",
    # candles / price action
    "green": "green candle", "red": "red candle", "inside_day": "inside day", "nr7": "narrowest range of 7 days",
    "gap_up": "gapped up >0.5%", "gap_down": "gapped down >0.5%",
    "close_high": "closed in top 25% of day's range", "close_low": "closed in bottom 25% of day's range",
    "up3": "3 up closes in a row", "down3": "3 down closes in a row",
    "break20_high": "closed above 20-day high", "break20_low": "closed below 20-day low",
    "near_52w_high": "within 3% of 52-week high", "near_52w_low": "within 3% of 52-week low",
    # volatility
    "squeeze": "Bollinger squeeze (bandwidth in lowest 20% of 120 days)", "atr_expanding": "ATR expanding (14 > 1.1 x 50)",
    # calendar
    "mon": "Monday", "tue": "Tuesday", "wed": "Wednesday", "thu": "Thursday", "fri": "Friday",
    "dte_0": "expiry day", "dte_1": "1 day to expiry", "dte_2_3": "2-3 days to expiry",
    "dte_4_7": "4-7 days to expiry", "dte_8p": "8+ days to expiry",
    "month_start": "first 3 trading days of month", "month_end": "last 3 trading days of month",
    # market regime
    "nifty_up": "NIFTY above its 50 EMA", "nifty_down": "NIFTY below its 50 EMA",
    "vix_low": "India VIX below 13", "vix_mid": "India VIX 13-18", "vix_high": "India VIX above 18",
    "vix_rising": "India VIX up >10% in 5 days",
    # option chain (NSE EOD, from Jul 2024)
    "pcr_high": "put/call OI ratio above 1.2", "pcr_low": "put/call OI ratio below 0.8",
    "ivr_low": "IV rank below 30%", "ivr_high": "IV rank above 70%",
    "above_maxpain": "close above max-pain strike", "below_maxpain": "close below max-pain strike",
    "fut_long_buildup": "futures long build-up (price up, OI up)",
    "fut_short_buildup": "futures short build-up (price down, OI up)",
}
OC_ATOMS = {"pcr_high", "pcr_low", "ivr_low", "ivr_high", "above_maxpain", "below_maxpain",
            "fut_long_buildup", "fut_short_buildup"}
# Atoms that can't co-occur (skip combining them).
EXCLUSIVE_GROUPS = [
    {"above_ema21", "below_ema21"}, {"ema21_rising", "ema21_falling"}, {"above_ema50", "below_ema50"},
    {"above_ema200", "below_ema200"}, {"stack_up", "stack_down"},
    {"rsi_lt30", "rsi_30_45", "rsi_45_55", "rsi_55_70", "rsi_gt70"}, {"rsi2_lt10", "rsi2_gt90"},
    {"adx_gt25", "adx_lt20"}, {"green", "red"}, {"gap_up", "gap_down"}, {"close_high", "close_low"},
    {"up3", "down3"}, {"break20_high", "break20_low"}, {"near_52w_high", "near_52w_low"},
    {"mon", "tue", "wed", "thu", "fri"}, {"dte_0", "dte_1", "dte_2_3", "dte_4_7", "dte_8p"},
    {"month_start", "month_end"}, {"nifty_up", "nifty_down"}, {"vix_low", "vix_mid", "vix_high"},
    {"pcr_high", "pcr_low"}, {"ivr_low", "ivr_high"}, {"above_maxpain", "below_maxpain"},
    {"fut_long_buildup", "fut_short_buildup"},
]


# ------------------------------------------------------------------ expiry calendar


TUE_SWITCH = date(2025, 9, 1)          # NSE moved expiries from Thursday to Tuesday (Sep 2025)
BANKNIFTY_WEEKLY_END = date(2024, 11, 20)  # weekly BANKNIFTY/FINNIFTY/MIDCPNIFTY contracts discontinued


MON, TUE, WED, THU, FRI = range(5)


def _weekly_day(symbol: str, d: date) -> Optional[int]:
    """Weekday of the weekly expiry on date d, or None if the symbol had no weekly contract then.
    Approximate exchange history; actual NSE dates (option-chain data, Jul 2024+) override it."""
    if symbol == "NIFTY":
        return THU if d < TUE_SWITCH else TUE
    if symbol == "SENSEX":
        return FRI if d < date(2025, 1, 1) else (TUE if d < TUE_SWITCH else THU)
    if d >= BANKNIFTY_WEEKLY_END:
        return None
    if symbol == "BANKNIFTY":
        return THU if d < date(2023, 9, 4) else WED
    if symbol == "FINNIFTY":
        return TUE
    if symbol == "MIDCPNIFTY":
        return MON
    return None


def _monthly_day(symbol: str, d: date) -> int:
    if symbol == "SENSEX":
        return FRI if d < date(2025, 1, 1) else (TUE if d < TUE_SWITCH else THU)
    return THU if d < TUE_SWITCH else TUE


def _last_weekday(y: int, m: int, wd: int) -> date:
    d = (date(y + (m == 12), m % 12 + 1, 1) - timedelta(days=1))
    while d.weekday() != wd:
        d -= timedelta(days=1)
    return d


def rule_expiries(symbol: str, start: date, end: date) -> list[date]:
    """Approximate historical expiry dates from the exchange's weekday rules (holidays not adjusted)."""
    sym = symbol.upper()
    out = set()
    d = start
    while d <= end + timedelta(days=40):
        wd = _weekly_day(sym, d)
        if wd is not None and d.weekday() == wd:
            out.add(d)
        if d.day == 1:
            out.add(_last_weekday(d.year, d.month, _monthly_day(sym, d)))
        d += timedelta(days=1)
    return sorted(out)


def days_to_expiry(symbol: str, index: pd.DatetimeIndex, actual_near: Optional[pd.Series] = None) -> np.ndarray:
    """Trading days from each bar to the next expiry. Uses NSE's actual near-expiry dates where the
    option-chain history has them, the weekday rule elsewhere."""
    dates = [t.date() for t in index]
    if not dates:
        return np.array([])
    exps = rule_expiries(symbol, dates[0], dates[-1])
    trading = pd.DatetimeIndex(index.normalize())
    pos = {d: i for i, d in enumerate(dates)}
    out = np.full(len(dates), np.nan)
    actual = {}
    if actual_near is not None and len(actual_near):
        actual = {k.date(): v.date() for k, v in actual_near.dropna().items()}
    ei = 0
    for i, d in enumerate(dates):
        exp = actual.get(d)
        if exp is None:
            while ei < len(exps) and exps[ei] < d:
                ei += 1
            if ei >= len(exps):
                continue
            exp = exps[ei]
        # count trading days between d and exp using the bar calendar where possible
        if exp in pos:
            out[i] = pos[exp] - i
        else:
            out[i] = int(np.busday_count(d, exp))  # expiry beyond data end or a non-trading day
    return out


# ------------------------------------------------------------------ atom matrix

def atom_frame(df: pd.DataFrame, symbol: str, nifty: Optional[pd.DataFrame], vix: Optional[pd.Series],
               oc: Optional[pd.DataFrame]) -> pd.DataFrame:
    """Boolean DataFrame (rows = daily bars, columns = ATOMS). False where an atom's inputs are missing."""
    o, h, l, c = df["open"], df["high"], df["low"], df["close"]
    e21, e50, e200 = ind.ema(c, 21), ind.ema(c, 50), ind.ema(c, 200)
    r14, r2 = ind.rsi(c), ind.rsi(c, 2)
    ax = ind.adx(df)["adx"]
    a14, a50 = ind.atr(df), ind.atr(df, 50)
    bw_pct = ind.bollinger(c)["bandwidth"].rolling(120, min_periods=60).rank(pct=True)
    rng = (h - l).replace(0, np.nan)
    pos_in_day = (c - l) / rng
    prev_c = c.shift()
    gap = o / prev_c - 1
    hi20, lo20 = h.rolling(20).max().shift(), l.rolling(20).min().shift()
    hi252, lo252 = h.rolling(252, min_periods=120).max(), l.rolling(252, min_periods=120).min()
    up = c > prev_c

    A = pd.DataFrame(index=df.index)
    A["above_ema21"], A["below_ema21"] = c > e21, c < e21
    A["ema21_rising"], A["ema21_falling"] = e21 > e21.shift(3), e21 < e21.shift(3)
    A["above_ema50"], A["below_ema50"] = c > e50, c < e50
    A["above_ema200"], A["below_ema200"] = c > e200, c < e200
    A["stack_up"], A["stack_down"] = (e21 > e50) & (e50 > e200), (e21 < e50) & (e50 < e200)
    A["touch21_hold"], A["touch21_reject"] = (l <= e21) & (c > e21), (h >= e21) & (c < e21)
    A["touch50_hold"], A["touch50_reject"] = (l <= e50) & (c > e50), (h >= e50) & (c < e50)
    A["rsi_lt30"], A["rsi_30_45"] = r14 < 30, (r14 >= 30) & (r14 < 45)
    A["rsi_45_55"], A["rsi_55_70"], A["rsi_gt70"] = (r14 >= 45) & (r14 < 55), (r14 >= 55) & (r14 <= 70), r14 > 70
    A["rsi2_lt10"], A["rsi2_gt90"] = r2 < 10, r2 > 90
    A["adx_gt25"], A["adx_lt20"] = ax > 25, ax < 20
    A["green"], A["red"] = c > o, c < o
    A["inside_day"] = (h < h.shift()) & (l > l.shift())
    A["nr7"] = rng <= rng.rolling(7).min()
    A["gap_up"], A["gap_down"] = gap > 0.005, gap < -0.005
    A["close_high"], A["close_low"] = pos_in_day >= 0.75, pos_in_day <= 0.25
    A["up3"] = up & up.shift(1, fill_value=False) & up.shift(2, fill_value=False)
    dn = c < prev_c
    A["down3"] = dn & dn.shift(1, fill_value=False) & dn.shift(2, fill_value=False)
    A["break20_high"], A["break20_low"] = c > hi20, c < lo20
    A["near_52w_high"], A["near_52w_low"] = c >= hi252 * 0.97, c <= lo252 * 1.03
    A["squeeze"], A["atr_expanding"] = bw_pct <= 0.2, a14 > 1.1 * a50

    dow = df.index.dayofweek
    for k, wd in zip(("mon", "tue", "wed", "thu", "fri"), range(5)):
        A[k] = dow == wd
    near = oc["near_expiry"] if oc is not None and len(oc) and "near_expiry" in oc else None
    if near is not None:
        near = near.copy()
        near.index = pd.DatetimeIndex(near.index).tz_localize(df.index.tz) if df.index.tz is not None else near.index
    dte = days_to_expiry(symbol, df.index, near)
    A["dte_0"], A["dte_1"] = dte == 0, dte == 1
    A["dte_2_3"], A["dte_4_7"], A["dte_8p"] = (dte >= 2) & (dte <= 3), (dte >= 4) & (dte <= 7), dte >= 8
    month = df.index.to_period("M")
    rank_in_month = pd.Series(1, index=df.index).groupby(month).cumsum()
    left_in_month = pd.Series(1, index=df.index)[::-1].groupby(month[::-1]).cumsum()[::-1]
    A["month_start"], A["month_end"] = rank_in_month <= 3, left_in_month <= 3

    if nifty is not None and len(nifty):
        n_up = (nifty["close"] > ind.ema(nifty["close"], 50)).reindex(df.index).ffill()
        A["nifty_up"], A["nifty_down"] = n_up == True, n_up == False  # noqa: E712 (NaN -> both False)
    else:
        A["nifty_up"] = A["nifty_down"] = False
    if vix is not None and len(vix):
        v = vix.copy()
        v.index = v.index.normalize()
        v = v[~v.index.duplicated(keep="last")].reindex(df.index.normalize()).ffill()
        v.index = df.index
        v5 = v / v.shift(5) - 1
        A["vix_low"], A["vix_mid"], A["vix_high"] = v < 13, (v >= 13) & (v <= 18), v > 18
        A["vix_rising"] = v5 > 0.10
    else:
        for k in ("vix_low", "vix_mid", "vix_high", "vix_rising"):
            A[k] = False

    if oc is not None and len(oc):
        x = oc.copy()
        x.index = pd.DatetimeIndex(x.index)
        if df.index.tz is not None and x.index.tz is None:
            x.index = x.index.tz_localize(df.index.tz)
        x = x.reindex(df.index)
        price_up = x["spot"].diff() > 0
        A["pcr_high"], A["pcr_low"] = x["pcr_oi"] > 1.2, x["pcr_oi"] < 0.8
        A["ivr_low"], A["ivr_high"] = x["iv_rank"] < 0.3, x["iv_rank"] > 0.7
        A["above_maxpain"], A["below_maxpain"] = c > x["max_pain"], c < x["max_pain"]
        A["fut_long_buildup"] = price_up & (x["fut_oi_chg"] > 0)
        A["fut_short_buildup"] = (x["spot"].diff() < 0) & (x["fut_oi_chg"] > 0)
        oc_defined = x["pcr_oi"].notna().to_numpy()
    else:
        for k in OC_ATOMS:
            A[k] = False
        oc_defined = np.zeros(len(df), dtype=bool)

    A = A[list(ATOMS)].fillna(False).astype(bool)
    A.attrs["oc_defined"] = oc_defined
    return A
