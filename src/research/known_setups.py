"""Backtest well-known, published trading setups on our own NSE data with exact rules.

Each setup is coded exactly as described in the strategy notes (entry, exit, stop, max hold), traded
on the underlying with costs, over ~2006-2026, and reported for two halves (2006-2015, 2016-2026) plus
year-by-year so we can see whether a published edge actually holds here. Option-selling setups need
strike-level chains and are tested separately.

    python -m src.research.known_setups
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Callable

import numpy as np
import pandas as pd

from .. import indicators as ind
from ..marketdata.categories import fno_stocks
from ..marketdata.store import drop_incomplete_bar, load_cached
from .discover import OUT_DIR

START = "2006-01-01"
COST = {"index": 0.0003, "stock": 0.0006}  # round trip, fraction of price


@dataclass
class Trade:
    symbol: str
    entry_date: pd.Timestamp
    ret: float      # net return, fraction
    r: float        # net return in units of the initial stop distance (R)


def _frame(sym: str) -> pd.DataFrame:
    df = drop_incomplete_bar(load_cached(sym, "1d"), "1d")
    if df.index.tz is not None:
        df.index = df.index.tz_localize(None)
    return df[df.index >= pd.Timestamp(START) - pd.Timedelta(days=400)]


def _walk(df, i_entry, entry_px, d, stop_px, exit_rule, max_hold, cost):
    """Hold from bar i_entry; stop checked intrabar (assumed first), exit_rule(j) -> exit at close j."""
    h, l, c, o = df["high"].to_numpy(), df["low"].to_numpy(), df["close"].to_numpy(), df["open"].to_numpy()
    n = len(df)
    last = min(n - 1, i_entry + max_hold)
    exit_px = None
    for j in range(i_entry, last + 1):
        if stop_px is not None and ((d == 1 and l[j] <= stop_px) or (d == -1 and h[j] >= stop_px)):
            gap = (d == 1 and o[j] < stop_px) or (d == -1 and o[j] > stop_px)
            exit_px = o[j] if (gap and j > i_entry) else stop_px
            break
        if exit_rule is not None and exit_rule(j):
            exit_px = c[j]
            break
        if j == last:
            exit_px = c[j]
    if exit_px is None or i_entry >= n:
        return None
    ret = d * (exit_px - entry_px) / entry_px - cost
    risk = abs(entry_px - stop_px) / entry_px if stop_px is not None else np.nan
    return ret, (ret / risk if risk and np.isfinite(risk) else np.nan)


# ------------------------------------------------------------------ setups

def rsi2_pullback(df, kind):
    """Connors: close > SMA200 and RSI(2) < 10 -> buy next open; exit first close above SMA5, max 5 days;
    protective stop 2 ATR."""
    c = df["close"]
    s200, s5, r2, atr = ind.sma(c, 200), ind.sma(c, 5), ind.rsi(c, 2), ind.atr(df)
    sig = (c > s200) & (r2 < 10)
    out, i, n = [], 0, len(df)
    idx = np.flatnonzero(sig.to_numpy())
    busy = -1
    for i in idx:
        if i <= busy or i + 1 >= n:
            continue
        e = df["open"].iloc[i + 1]
        res = _walk(df, i + 1, e, 1, e - 2 * atr.iloc[i], lambda j: c.iloc[j] > s5.iloc[j], 5, COST[kind])
        if res:
            out.append((df.index[i + 1], *res))
            busy = i + 6
    return out


def ibs_reversal(df, kind):
    """Pagonidis IBS: close > SMA200 and IBS = (C-L)/(H-L) < 0.2 -> buy at that close, sell next close.
    (Needs a market-on-close order around 15:25-15:30.) No stop; R uses a nominal 1 ATR."""
    c, h, l = df["close"], df["high"], df["low"]
    ibs = (c - l) / (h - l).replace(0, np.nan)
    s200, atr = ind.sma(c, 200), ind.atr(df)
    sig = ((c > s200) & (ibs < 0.2)).to_numpy()
    out = []
    for i in np.flatnonzero(sig[:-1]):
        ret = (c.iloc[i + 1] - c.iloc[i]) / c.iloc[i] - COST[kind]
        out.append((df.index[i], ret, ret / (atr.iloc[i] / c.iloc[i])))
    return out


def turn_of_month(df, kind):
    """Buy the open of the last trading day of the month, sell the close of the 3rd trading day of the
    next month. Nominal R = 1 ATR."""
    atr = ind.atr(df)
    month = df.index.to_period("M")
    pos = pd.Series(range(len(df)), index=df.index)
    out = []
    for m, grp in pos.groupby(month):
        last_i = grp.iloc[-1]
        nxt = pos[(month > m)]
        if len(nxt) < 3:
            continue
        exit_i = nxt.iloc[2]
        e, x = df["open"].iloc[last_i], df["close"].iloc[exit_i]
        ret = (x - e) / e - COST[kind]
        out.append((df.index[last_i], ret, ret / (atr.iloc[last_i - 1] / e) if last_i else np.nan))
    return out


def high_52w_breakout(df, kind):
    """Close at a new 252-day closing high -> buy next open, hold 20 days, stop 2 ATR (52-week-high effect)."""
    c, atr = df["close"], ind.atr(df)
    prior_high = c.rolling(252, min_periods=200).max().shift()
    sig = (c > prior_high).to_numpy()
    out, busy, n = [], -1, len(df)
    for i in np.flatnonzero(sig):
        if i <= busy or i + 1 >= n:
            continue
        e = df["open"].iloc[i + 1]
        res = _walk(df, i + 1, e, 1, e - 2 * atr.iloc[i], None, 20, COST[kind])
        if res:
            out.append((df.index[i + 1], *res))
            busy = i + 21
    return out


def trend_pullback_21ema(df, kind):
    """Pullback in an uptrend: 21 EMA > 50 EMA > 200 EMA, low touches the 21 EMA, close back above it ->
    buy next open; stop 1.5 ATR, target 2 ATR, max 10 days."""
    c, h, l = df["close"], df["high"], df["low"]
    e21, e50, e200, atr = ind.ema(c, 21), ind.ema(c, 50), ind.ema(c, 200), ind.atr(df)
    sig = ((e21 > e50) & (e50 > e200) & (l <= e21) & (c > e21)).to_numpy()
    out, busy, n = [], -1, len(df)
    for i in np.flatnonzero(sig):
        if i <= busy or i + 1 >= n:
            continue
        e = df["open"].iloc[i + 1]
        tgt = e + 2 * atr.iloc[i]
        res = _walk(df, i + 1, e, 1, e - 1.5 * atr.iloc[i], lambda j: h.iloc[j] >= tgt, 10, COST[kind])
        if res:
            out.append((df.index[i + 1], *res))
            busy = i + 11
    return out


def overnight_drift(df, kind):
    """Buy at the close, sell at the next open, every day (overnight return), vs. holding open->close."""
    c, o = df["close"], df["open"]
    atr = ind.atr(df)
    out = []
    for i in range(len(df) - 1):
        ret = (o.iloc[i + 1] - c.iloc[i]) / c.iloc[i] - COST[kind]
        out.append((df.index[i], ret, ret / (atr.iloc[i] / c.iloc[i]) if atr.iloc[i] > 0 else np.nan))
    return out


def tsmom_200(df, kind):
    """Time-series momentum: hold long only while close > SMA200 (checked daily, trade next open)."""
    c, o = df["close"], df["open"]
    s200, atr = ind.sma(c, 200), ind.atr(df)
    above = (c > s200).to_numpy()
    out, i, n = [], 200, len(df)
    while i < n - 1:
        if above[i]:
            j = i + 1
            while j < n - 1 and above[j]:
                j += 1
            e, x = o.iloc[i + 1], o.iloc[min(j + 1, n - 1)]
            ret = (x - e) / e - COST[kind]
            out.append((df.index[i + 1], ret, ret / (2 * atr.iloc[i] / e)))
            i = j + 1
        else:
            i += 1
    return out


def overbought_short(df, kind):
    """Short-side mirror of RSI(2): close < SMA200 and RSI(2) > 90 -> buy PE (short) next open; exit first
    close below SMA5, max 5 days, stop 2 ATR. (Indian evidence says short-side RSI setups lose.)"""
    c = df["close"]
    s200, s5, r2, atr = ind.sma(c, 200), ind.sma(c, 5), ind.rsi(c, 2), ind.atr(df)
    sig = ((c < s200) & (r2 > 90)).to_numpy()
    out, busy, n = [], -1, len(df)
    for i in np.flatnonzero(sig):
        if i <= busy or i + 1 >= n:
            continue
        e = df["open"].iloc[i + 1]
        res = _walk(df, i + 1, e, -1, e + 2 * atr.iloc[i], lambda j: c.iloc[j] < s5.iloc[j], 5, COST[kind])
        if res:
            out.append((df.index[i + 1], *res))
            busy = i + 6
    return out


SETUPS: dict[str, tuple[str, Callable]] = {
    "rsi2_pullback": ("Connors RSI(2) pullback above 200 SMA (long)", rsi2_pullback),
    "ibs_reversal": ("IBS < 0.2 above 200 SMA, close-to-close (long)", ibs_reversal),
    "turn_of_month": ("Turn of the month: last day open -> 3rd day close (long)", turn_of_month),
    "high_52w_breakout": ("New 52-week closing high, hold 20 days (long)", high_52w_breakout),
    "trend_pullback_21ema": ("Uptrend pullback to 21 EMA, 2 ATR target / 1.5 ATR stop (long)", trend_pullback_21ema),
    "tsmom_200": ("Time-series momentum: long while above 200 SMA", tsmom_200),
    "overnight_drift": ("Overnight drift: buy close, sell next open, every day", overnight_drift),
    "overbought_short": ("RSI(2) > 90 below 200 SMA (short / buy PE)", overbought_short),
}


def summarise(rows: list[tuple]) -> dict:
    if not rows:
        return {"trades": 0}
    df = pd.DataFrame(rows, columns=["date", "ret", "r"])
    df = df[df["date"] >= pd.Timestamp(START)]
    if df.empty:
        return {"trades": 0}
    per_day = df.groupby("date")["ret"].mean()

    def block(x, pd_):
        return {"trades": int(len(x)), "days": int(len(pd_)), "win_rate": round(float((x["ret"] > 0).mean()), 4),
                "avg_ret_pct": round(float(x["ret"].mean() * 100), 3), "avg_r": round(float(x["r"].mean()), 3),
                "day_win_rate": round(float((pd_ > 0).mean()), 4)}

    first = df[df["date"] < "2016-01-01"]
    second = df[df["date"] >= "2016-01-01"]
    yearly = df.groupby(df["date"].dt.year)["ret"].agg(["mean", "size"])
    return {
        "all": block(df, per_day),
        "2006_2015": block(first, per_day[per_day.index < "2016-01-01"]) if len(first) else {"trades": 0},
        "2016_2026": block(second, per_day[per_day.index >= "2016-01-01"]) if len(second) else {"trades": 0},
        "years_positive": f"{int((yearly['mean'] > 0).sum())}/{len(yearly)}",
    }


def run() -> dict:
    stocks = sorted(fno_stocks())
    universes = {"NIFTY": ["NIFTY"], "BANKNIFTY": ["BANKNIFTY"], "F&O stocks": stocks}
    frames = {}
    for s in ["NIFTY", "BANKNIFTY", *stocks]:
        try:
            df = _frame(s)
            if len(df) > 300:
                frames[s] = df
        except Exception:
            continue
    out = {"start": START, "results": {}}
    for key, (label, fn) in SETUPS.items():
        out["results"][key] = {"label": label}
        for uname, syms in universes.items():
            kind = "index" if uname in ("NIFTY", "BANKNIFTY") else "stock"
            rows = []
            for s in syms:
                if s in frames:
                    rows.extend(fn(frames[s], kind))
            out["results"][key][uname] = summarise(rows)
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    (OUT_DIR / "known_setups.json").write_text(json.dumps(out, indent=1, default=str))
    return out


if __name__ == "__main__":
    import warnings
    warnings.filterwarnings("ignore")
    res = run()
    for key, v in res["results"].items():
        print(f"\n== {v['label']}")
        for u in ("NIFTY", "BANKNIFTY", "F&O stocks"):
            s = v[u]
            if not s.get("all", {}).get("trades"):
                print(f"   {u:11s} no trades")
                continue
            a, b, c = s["all"], s["2006_2015"], s["2016_2026"]
            def f(x):
                return "n/a" if not x.get("trades") else f"win {x['win_rate']:.0%} avg {x['avg_ret_pct']:+.2f}% ({x['avg_r']:+.2f}R) n={x['trades']}"
            print(f"   {u:11s} ALL {f(a)} | 06-15 {f(b)} | 16-26 {f(c)} | yrs+ {s['years_positive']}")


# ------------------------------------------------------------------ setups suggested by another AI (Gemini)

def tom_t2_t3(df, kind):
    """TOM variant: buy at the close of the 2nd-to-last trading day, sell the close of the 3rd trading day
    of the next month; stop if close falls 1.5% below entry."""
    c = df["close"]
    month = df.index.to_period("M")
    pos = pd.Series(range(len(df)), index=df.index)
    atr = ind.atr(df)
    out = []
    for m, grp in pos.groupby(month):
        if len(grp) < 2:
            continue
        ei = grp.iloc[-2]
        nxt = pos[month > m]
        if len(nxt) < 3:
            continue
        xi = nxt.iloc[2]
        e = c.iloc[ei]
        x = c.iloc[xi]
        for j in range(ei + 1, xi + 1):  # closing stop
            if c.iloc[j] < e * 0.985:
                x = c.iloc[j]
                break
        ret = (x - e) / e - COST[kind]
        out.append((df.index[ei], ret, ret / 0.015))
    return out


def nr7_squeeze_breakout(df, kind):
    """NR7 day with Bollinger bandwidth in lowest 15% of 120 days. Next day: if high breaks the NR7 high,
    long at that level (stop NR7 low, target 2R, max 3 days); if low breaks the NR7 low, short mirror."""
    h, l, c, o = df["high"], df["low"], df["close"], df["open"]
    rng = h - l
    bw = ind.bollinger(c)["bandwidth"].rolling(120, min_periods=60).rank(pct=True)
    sig = ((rng <= rng.rolling(7).min()) & (bw <= 0.15)).to_numpy()
    H, L, C, O = h.to_numpy(), l.to_numpy(), c.to_numpy(), o.to_numpy()
    out, n = [], len(df)
    for i in np.flatnonzero(sig):
        j0 = i + 1
        if j0 >= n:
            continue
        up, dn = H[j0] > H[i], L[j0] < L[i]
        if up == dn:  # no break, or both (ambiguous inside one daily bar): skip
            continue
        d = 1 if up else -1
        entry = max(O[j0], H[i]) if d == 1 else min(O[j0], L[i])
        stop = L[i] if d == 1 else H[i]
        risk = abs(entry - stop)
        if risk <= 0:
            continue
        target = entry + d * 2 * risk
        exit_px = C[min(n - 1, j0 + 2)]
        for j in range(j0, min(n, j0 + 3)):
            if (d == 1 and L[j] <= stop) or (d == -1 and H[j] >= stop):
                exit_px = stop
                break
            if (d == 1 and H[j] >= target) or (d == -1 and L[j] <= target):
                exit_px = target
                break
        ret = d * (exit_px - entry) / entry - COST[kind]
        out.append((df.index[j0], ret, ret / (risk / entry)))
    return out


def momentum_12_1_top10(frames: dict, nifty: pd.DataFrame) -> list[tuple]:
    """Monthly: rank F&O stocks by 12-1 month return, require stock and NIFTY above their 200 SMA, buy the
    top 10 at the next open, hold ~1 month (to the next rebalance). Stop: close below entry - 1.5 ATR."""
    n_close = nifty["close"]
    n_ok = n_close > ind.sma(n_close, 200)
    month_ends = n_close.groupby(n_close.index.to_period("M")).tail(1).index
    data = {}
    for s, df in frames.items():
        c = df["close"]
        data[s] = (df, c, ind.sma(c, 200), ind.atr(df), c.shift(21) / c.shift(252) - 1)
    out = []
    for k in range(len(month_ends) - 1):
        d0, d1 = month_ends[k], month_ends[k + 1]
        if d0 < pd.Timestamp(START) or not bool(n_ok.get(d0, False)):
            continue
        scores = []
        for s, (df, c, s200, atr, mom) in data.items():
            if d0 in c.index and np.isfinite(mom.get(d0, np.nan)) and c.get(d0) > s200.get(d0, np.inf):
                scores.append((mom[d0], s))
        for _, s in sorted(scores, reverse=True)[:10]:
            df, c, s200, atr, _m = data[s]
            i = df.index.get_loc(d0)
            if i + 1 >= len(df):
                continue
            e = df["open"].iloc[i + 1]
            stop = e - 1.5 * atr.iloc[i]
            x = None
            for j in range(i + 1, len(df)):
                if c.iloc[j] < stop:
                    x = c.iloc[j]
                    break
                if df.index[j] >= d1:
                    x = c.iloc[j]
                    break
            if x is None:
                continue
            ret = (x - e) / e - COST["stock"]
            out.append((df.index[i + 1], ret, ret / (1.5 * atr.iloc[i] / e)))
    return out


def gap_volume_drift(df, kind):
    """Earnings-drift proxy (no earnings calendar yet): day's return beyond +/-4% and beyond 2 ATR with
    volume > 2.5x its 20-day average -> trade in the gap's direction at that close, hold 10 days, stop if
    the close returns inside the gap midpoint."""
    c, v = df["close"], df["volume"]
    prev = c.shift()
    ret1 = c / prev - 1
    atr = ind.atr(df)
    vol_ok = v > 2.5 * v.rolling(20).mean()
    up = (ret1 > 0.04) & (ret1 > 2 * atr.shift() / prev) & vol_ok
    dn = (ret1 < -0.04) & (ret1 < -2 * atr.shift() / prev) & vol_ok
    out, n = [], len(df)
    C = c.to_numpy()
    for mask, d in ((up, 1), (dn, -1)):
        for i in np.flatnonzero(mask.to_numpy()):
            if i + 1 >= n:
                continue
            e = C[i]
            mid = (C[i] + prev.iloc[i]) / 2
            x = C[min(n - 1, i + 10)]
            for j in range(i + 1, min(n, i + 11)):
                if (d == 1 and C[j] < mid) or (d == -1 and C[j] > mid):
                    x = C[j]
                    break
            ret = d * (x - e) / e - COST[kind]
            out.append((df.index[i], ret, ret / (abs(e - mid) / e)))
    return out


GEMINI_SETUPS = {
    "tom_t2_t3": ("Gemini #5: TOM, buy close T-2, sell close T+3, 1.5% stop", tom_t2_t3),
    "nr7_squeeze_breakout": ("Gemini #9: NR7 + Bollinger squeeze breakout, 2R target, 3 days", nr7_squeeze_breakout),
    "gap_volume_drift": ("Gemini #6 proxy: big gap + 2.5x volume drift, 10 days", gap_volume_drift),
}


def run_gemini() -> dict:
    stocks = sorted(fno_stocks())
    frames = {}
    for s in ["NIFTY", "BANKNIFTY", *stocks]:
        try:
            df = _frame(s)
            if len(df) > 300:
                frames[s] = df
        except Exception:
            continue
    out = {"results": {}}
    for key, (label, fn) in GEMINI_SETUPS.items():
        out["results"][key] = {"label": label}
        for uname, syms in {"NIFTY": ["NIFTY"], "BANKNIFTY": ["BANKNIFTY"], "F&O stocks": stocks}.items():
            kind = "index" if uname in ("NIFTY", "BANKNIFTY") else "stock"
            rows = [r for s in syms if s in frames for r in fn(frames[s], kind)]
            out["results"][key][uname] = summarise(rows)
    stock_frames = {s: f for s, f in frames.items() if s not in ("NIFTY", "BANKNIFTY")}
    out["results"]["momentum_12_1"] = {"label": "Gemini #3: 12-1 momentum top 10, monthly, trend filters",
                                       "F&O stocks": summarise(momentum_12_1_top10(stock_frames, frames["NIFTY"]))}
    (OUT_DIR / "gemini_setups.json").write_text(json.dumps(out, indent=1, default=str))
    return out


# ------------------------------------------------------------------ setups suggested by GPT (NSE_OPTIONS_RESEARCH.md)

def _month_ends(index: pd.DatetimeIndex) -> pd.DatetimeIndex:
    s = pd.Series(index, index=index)
    return pd.DatetimeIndex(s.groupby(index.to_period("M")).tail(1).values)


def _hold(df, i_signal, d, h=20):
    """Enter next session's close (GPT uses 15:25 entry), exit h sessions after entry at the close."""
    c = df["close"].to_numpy()
    ei, xi = i_signal + 1, i_signal + 1 + h
    if xi >= len(c):
        return None
    return d * (c[xi] - c[ei]) / c[ei]


def monthly_rank_trades(frames, score_fn, pick, d, h=20):
    """Each month-end rank stocks by score_fn(df, i); pick(sorted list) -> chosen symbols; trade direction d."""
    any_df = next(iter(frames.values()))
    ref = max(frames.values(), key=len)
    out = []
    for me in _month_ends(ref.index):
        if me < pd.Timestamp(START):
            continue
        scores = []
        for s, df in frames.items():
            if me in df.index:
                i = df.index.get_loc(me)
                v = score_fn(df, i)
                if v is not None and np.isfinite(v):
                    scores.append((v, s, i))
        scores.sort(key=lambda x: (-x[0], x[1]))
        for v, s, i in pick(scores):
            ret = _hold(frames[s], i, d, h)
            if ret is None:
                continue
            ret -= COST["stock"]
            atr = ind.atr(frames[s]).iloc[i] / frames[s]["close"].iloc[i]
            out.append((frames[s].index[i], ret, ret / (2 * atr) if atr > 0 else np.nan))
    return out


def gpt_momentum(frames, side):
    score = lambda df, i: (df["close"].iloc[i - 21] / df["close"].iloc[i - 252] - 1) if i >= 252 else None
    dec = lambda sc: sc[: max(1, len(sc) // 10)] if side == 1 else sc[-max(1, len(sc) // 10):]
    return monthly_rank_trades(frames, score, dec, side)


def gpt_near_high(frames):
    def score(df, i):
        if i < 251:
            return None
        c = df["close"].iloc[i - 251: i + 1]
        return float(c.iloc[-1] / c.max())
    return monthly_rank_trades(frames, score, lambda sc: sc[: max(1, len(sc) // 10)], 1)


def gpt_index_tsmom(df, kind):
    """Month-end: CE if close > close 252 sessions ago, PE if below; enter next close, hold 20 sessions."""
    c = df["close"]
    out = []
    for me in _month_ends(df.index):
        i = df.index.get_loc(me)
        if me < pd.Timestamp(START) or i < 252:
            continue
        d = 1 if c.iloc[i] > c.iloc[i - 252] else (-1 if c.iloc[i] < c.iloc[i - 252] else 0)
        if d == 0:
            continue
        ret = _hold(df, i, d)
        if ret is None:
            continue
        ret -= COST[kind]
        atr = ind.atr(df).iloc[i] / c.iloc[i]
        out.append((me, ret, ret / (2 * atr)))
    return out


def gpt_industry_momentum(frames, sectors: dict[str, str]):
    """Month-end: 6-month return averaged by sector (>= 5 stocks); CE on every stock in the best sector,
    PE on every stock in the worst. NOTE: uses today's sector map (not point-in-time)."""
    ref = max(frames.values(), key=len)
    out_l, out_s = [], []
    for me in _month_ends(ref.index):
        if me < pd.Timestamp(START):
            continue
        by_sec: dict[str, list] = {}
        for s, df in frames.items():
            sec = sectors.get(s)
            if not sec or me not in df.index:
                continue
            i = df.index.get_loc(me)
            if i < 126:
                continue
            by_sec.setdefault(sec, []).append((s, i, df["close"].iloc[i] / df["close"].iloc[i - 126] - 1))
        means = sorted(((np.mean([x[2] for x in v]), k) for k, v in by_sec.items() if len(v) >= 5), key=lambda x: (-x[0], x[1]))
        if len(means) < 2:
            continue
        for (sec, d, bucket) in ((means[0][1], 1, out_l), (means[-1][1], -1, out_s)):
            for s, i, _ in by_sec[sec]:
                ret = _hold(frames[s], i, d)
                if ret is None:
                    continue
                ret -= COST["stock"]
                atr = ind.atr(frames[s]).iloc[i] / frames[s]["close"].iloc[i]
                bucket.append((frames[s].index[i], ret, ret / (2 * atr) if atr > 0 else np.nan))
    return out_l, out_s


def run_gpt() -> dict:
    from ..marketdata.categories import nifty500
    stocks = sorted(fno_stocks())
    frames = {}
    for s in ["NIFTY", "BANKNIFTY", "FINNIFTY", *stocks]:
        try:
            df = _frame(s)
            if len(df) > 300:
                frames[s] = df
        except Exception:
            continue
    sf = {s: f for s, f in frames.items() if s in stocks}
    n5 = nifty500()
    sectors = dict(zip(n5["symbol"], n5["industry"]))
    ind_l, ind_s = gpt_industry_momentum(sf, sectors)
    res = {
        "GPT #1 momentum top decile -> CE": summarise(gpt_momentum(sf, 1)),
        "GPT #1 momentum bottom decile -> PE": summarise(gpt_momentum(sf, -1)),
        "GPT #3 near 52-week high top decile -> CE": summarise(gpt_near_high(sf)),
        "GPT #7 industry momentum best sector -> CE": summarise(ind_l),
        "GPT #7 industry momentum worst sector -> PE": summarise(ind_s),
    }
    for idx in ("NIFTY", "BANKNIFTY", "FINNIFTY"):
        if idx in frames:
            res[f"GPT #4 index 12m trend ({idx})"] = summarise(gpt_index_tsmom(frames[idx], "index"))
    (OUT_DIR / "gpt_setups.json").write_text(json.dumps(res, indent=1, default=str))
    return res
