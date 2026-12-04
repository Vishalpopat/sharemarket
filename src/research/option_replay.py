"""Replay the confirmed setups on REAL NSE option prices, on a point-in-time F&O universe.

Point-in-time universe: a stock is eligible on date t only if NSE's F&O file for t lists options on it
(no backfilling today's F&O list into the past).

Option replay (protocol after the GPT research notes):
- Signal after close t; entry at the settlement of session t+1; exit at the settlement of the exit session.
  Settlements are marks, not guaranteed fills: costs below approximate the difference.
- Contract: stock setups use the earliest MONTHLY expiry with 30-65 calendar days left and a ~5% ITM strike
  (K(0.95) for CE, K(1.05) for PE). Index setups use ~2% ITM on the earliest expiry with >= 10 days left.
- Liquidity: the chosen strike must have traded (volume > 0) on the entry day; otherwise the nearest traded
  strike on the in-the-money side is used, else the trade is skipped. Prices below intrinsic are lifted to it.
- Costs per side: slippage (index 0.5%, stock 2% of premium) + exchange/SEBI/GST/stamp ~0.06% of premium,
  plus STT on the sell side at the rate in force on that date.
- R = net P&L / premium paid (the debit is the risk). Win = net P&L > 0.
"""
from __future__ import annotations

import json
import math
from datetime import date, timedelta
from functools import lru_cache
from typing import Optional

import numpy as np
import pandas as pd

from .. import indicators as ind
from ..marketdata import optionchain
from ..marketdata.store import drop_incomplete_bar, load_cached
from .discover import OUT_DIR

SLIPPAGE = {"index": 0.005, "stock": 0.02}
FEES = 0.0006
REGIMES = [("2011-2024 (weekly era)", "2011-01-01", "2024-11-20"),
           ("Nov 2024 - Aug 2025 (one weekly index)", "2024-11-20", "2025-09-01"),
           ("Sep 2025 + (Tuesday expiries)", "2025-09-01", "2100-01-01")]


def stt_rate(d: date) -> float:
    """STT on the sale of an option, as a fraction of premium, by date."""
    if d < date(2016, 6, 1):
        return 0.00017
    if d < date(2023, 4, 1):
        return 0.0005
    if d < date(2024, 10, 1):
        return 0.000625
    return 0.001


# ------------------------------------------------------------------ data access

@lru_cache(maxsize=1)
def _summary() -> pd.DataFrame:
    s = optionchain.load_summary()
    s["d"] = s["date"].dt.date
    return s


@lru_cache(maxsize=1)
def trading_days() -> list[date]:
    return sorted(set(optionchain.chain_days()) & set(optionchain.stock_chain_days()))


@lru_cache(maxsize=1)
def universe_by_day() -> dict[date, frozenset]:
    s = _summary()
    return {d: frozenset(g["symbol"]) for d, g in s.groupby("d")}


def fno_on(d: date) -> frozenset:
    u = universe_by_day()
    if d in u:
        return u[d]
    prior = [x for x in u if x <= d]
    return u[max(prior)] if prior else frozenset()


@lru_cache(maxsize=600)
def _chain(d: date, index: bool) -> pd.DataFrame:
    return optionchain.load_chain(d) if index else optionchain.load_stock_chain(d)


def _session_after(d: date, n: int) -> Optional[date]:
    days = trading_days()
    import bisect
    i = bisect.bisect_right(days, d) + n - 1
    return days[i] if 0 <= i < len(days) else None


# ------------------------------------------------------------------ contract selection + pricing

def pick_contract(symbol: str, d: date, direction: int, index: bool, min_dte: int, max_dte: int,
                  monthly_only: bool, itm: float) -> Optional[dict]:
    ch = _chain(d, index)
    if ch.empty:
        return None
    c = ch[(ch["symbol"] == symbol) & (ch["cp"] == ("CE" if direction == 1 else "PE"))]
    if c.empty:
        return None
    spot = float(c["spot"].dropna().iloc[0]) if c["spot"].notna().any() else None
    if not spot:
        return None
    exps = sorted(e.date() for e in c["expiry"].unique())
    if monthly_only:
        # monthly = the last expiry of its calendar month
        by_month: dict = {}
        for e in exps:
            by_month[(e.year, e.month)] = max(by_month.get((e.year, e.month), e), e)
        exps = sorted(by_month.values())
    exps = [e for e in exps if min_dte <= (e - d).days <= max_dte]
    if not exps:
        return None
    exp = exps[0]
    ce = c[c["expiry"].dt.date == exp]
    target = spot * (1 - itm) if direction == 1 else spot * (1 + itm)
    traded = ce[(ce["volume"] > 0) & (ce["settle"] > 0)]
    # Stay on the requested side of the money: substituting an OTM strike for an ITM request (or vice
    # versa) would be a different trade. ATM (itm == 0) takes the nearest traded strike either side.
    if itm > 0:
        traded = traded[(traded["strike"] <= spot) if direction == 1 else (traded["strike"] >= spot)]
    elif itm < 0:
        traded = traded[(traded["strike"] >= spot) if direction == 1 else (traded["strike"] <= spot)]
    if traded.empty:
        return None
    traded = traded.assign(dist=(traded["strike"] - target).abs())
    row = traded.sort_values(["dist", "strike"], ascending=[True, direction == 1]).iloc[0]
    return {"symbol": symbol, "expiry": exp, "strike": float(row["strike"]), "cp": row["cp"],
            "entry_date": d, "spot": spot, "price": _fair(float(row["settle"]), spot, float(row["strike"]), direction)}


def _fair(px: float, spot: float, strike: float, direction: int) -> float:
    intrinsic = max(0.0, (spot - strike) if direction == 1 else (strike - spot))
    return max(px, intrinsic * 0.98)


def price_on(contract: dict, d: date, index: bool) -> Optional[float]:
    ch = _chain(d, index)
    if ch.empty:
        return None
    r = ch[(ch["symbol"] == contract["symbol"]) & (ch["cp"] == contract["cp"]) &
           (ch["strike"] == contract["strike"]) & (ch["expiry"].dt.date == contract["expiry"])]
    if r.empty or not (r["settle"].iloc[0] > 0):
        # strike drifted outside the stored band: value at intrinsic from that day's spot
        spot_rows = ch[ch["symbol"] == contract["symbol"]]["spot"].dropna()
        if spot_rows.empty:
            return None
        spot = float(spot_rows.iloc[0])
        return max(0.0, (spot - contract["strike"]) if contract["cp"] == "CE" else (contract["strike"] - spot))
    spot = float(r["spot"].iloc[0]) if r["spot"].notna().any() else contract["spot"]
    return _fair(float(r["settle"].iloc[0]), spot, contract["strike"], 1 if contract["cp"] == "CE" else -1)


MONEYNESS = {"ITM": {"index": 0.02, "stock": 0.05}, "ATM": {"index": 0.0, "stock": 0.0},
             "OTM": {"index": -0.02, "stock": -0.05}}


def replay_trade(symbol: str, signal_day: date, direction: int, hold: int, index: bool,
                 strike_choice: str = "ITM") -> Optional[dict]:
    entry_day = _session_after(signal_day, 1)
    if entry_day is None:
        return None
    m = MONEYNESS[strike_choice]["index" if index else "stock"]
    if index:
        con = pick_contract(symbol, entry_day, direction, True, 10, 45, False, m)
    else:
        con = pick_contract(symbol, entry_day, direction, False, 30, 65, True, m)
    if con is None:
        return None
    exit_day = _session_after(entry_day, hold)
    # exit no later than 5 sessions before expiry (avoid physical-settlement window for stocks)
    days = trading_days()
    pre_exp = [x for x in days if x < con["expiry"]]
    if len(pre_exp) >= 5:
        exit_day = min(exit_day, pre_exp[-5]) if exit_day else pre_exp[-5]
    if exit_day is None or exit_day <= entry_day:
        return None
    px_exit = price_on(con, exit_day, index)
    if px_exit is None:
        return None
    slip = SLIPPAGE["index" if index else "stock"]
    buy = con["price"] * (1 + slip + FEES)
    sell = px_exit * (1 - slip - FEES - stt_rate(exit_day))
    gross_r = (px_exit - con["price"]) / con["price"]
    net_r = (sell - buy) / buy
    return {"symbol": symbol, "signal": signal_day.isoformat(), "entry": entry_day.isoformat(),
            "exit": exit_day.isoformat(), "direction": direction, "strike": con["strike"],
            "expiry": con["expiry"].isoformat(), "entry_px": round(con["price"], 2), "exit_px": round(px_exit, 2),
            "gross_r": round(gross_r, 4), "net_r": round(net_r, 4)}


# ------------------------------------------------------------------ signals (point-in-time universe)

def _daily(sym: str) -> pd.DataFrame:
    df = drop_incomplete_bar(load_cached(sym, "1d"), "1d")
    if df.index.tz is not None:
        df.index = df.index.tz_localize(None)
    return df


def _month_end_days() -> list[date]:
    days = trading_days()
    out = []
    for i, d in enumerate(days):
        if i + 1 == len(days) or days[i + 1].month != d.month:
            out.append(d)
    return out


def monthly_top_decile(score_fn, frames: dict) -> list[tuple[str, date, int]]:
    out = []
    for me in _month_end_days():
        elig = fno_on(me)
        ts = pd.Timestamp(me)
        scores = []
        for s, df in frames.items():
            if s not in elig or ts not in df.index:
                continue
            v = score_fn(df, df.index.get_loc(ts))
            if v is not None and np.isfinite(v):
                scores.append((v, s))
        if len(scores) < 20:
            continue
        scores.sort(key=lambda x: (-x[0], x[1]))
        out.extend((s, me, 1) for _, s in scores[: len(scores) // 10])
    return out


def sig_momentum(frames):
    return monthly_top_decile(lambda df, i: df["close"].iloc[i - 21] / df["close"].iloc[i - 252] - 1 if i >= 252 else None, frames)


def sig_near_high(frames):
    def f(df, i):
        if i < 251:
            return None
        c = df["close"].iloc[i - 251: i + 1]
        return float(c.iloc[-1] / c.max())
    return monthly_top_decile(f, frames)


def sig_best_sector(frames, sectors):
    out = []
    for me in _month_end_days():
        elig, ts = fno_on(me), pd.Timestamp(me)
        by: dict[str, list] = {}
        for s, df in frames.items():
            if s in elig and sectors.get(s) and ts in df.index:
                i = df.index.get_loc(ts)
                if i >= 126:
                    by.setdefault(sectors[s], []).append((s, df["close"].iloc[i] / df["close"].iloc[i - 126] - 1))
        means = sorted(((np.mean([x[1] for x in v]), k) for k, v in by.items() if len(v) >= 5), key=lambda x: (-x[0], x[1]))
        if means:
            out.extend((s, me, 1) for s, _ in by[means[0][1]])
    return out


def sig_tom(index_sym: str):
    """Signal on the 3rd-last session; entry 2nd-last; hold 4 sessions (exit 3rd session of new month)."""
    days = trading_days()
    out = []
    for i, d in enumerate(days):
        if i + 2 < len(days) and days[i + 2].month == d.month and (i + 3 == len(days) or days[i + 3].month != d.month):
            out.append((index_sym, d, 1))
    return out


def sig_nr7(index_sym: str, df: pd.DataFrame):
    """NR7 + squeeze; the breakout day's close decides the side; trade from the next session for 3 sessions."""
    h, l, c = df["high"], df["low"], df["close"]
    rng = h - l
    bw = ind.bollinger(c)["bandwidth"].rolling(120, min_periods=60).rank(pct=True)
    sig = ((rng <= rng.rolling(7).min()) & (bw <= 0.15)).to_numpy()
    out = []
    for i in np.flatnonzero(sig):
        if i + 1 >= len(df):
            continue
        j = i + 1
        if c.iloc[j] > h.iloc[i]:
            out.append((index_sym, df.index[j].date(), 1))
        elif c.iloc[j] < l.iloc[i]:
            out.append((index_sym, df.index[j].date(), -1))
    return out


# ------------------------------------------------------------------ evaluation

def _underlying_ret(frames, sym, sig_day: date, d: int, hold: int) -> Optional[float]:
    df = frames.get(sym)
    if df is None:
        return None
    ts = pd.Timestamp(sig_day)
    if ts not in df.index:
        return None
    i = df.index.get_loc(ts)
    if i + 1 + hold >= len(df):
        return None
    c = df["close"].to_numpy()
    return d * (c[i + 1 + hold] - c[i + 1]) / c[i + 1]


def evaluate(name: str, signals, hold: int, index: bool, frames: dict, rng=np.random.default_rng(0),
             strike_choice: str = "ITM") -> dict:
    first, last = trading_days()[0], trading_days()[-1]
    trades = []
    for sym, d, direction in signals:
        if not (first <= d <= last):
            continue
        t = replay_trade(sym, d, direction, hold, index, strike_choice)
        if t:
            t["underlying_ret"] = _underlying_ret(frames, sym, d, direction, hold)
            trades.append(t)
    if not trades:
        return {"name": name, "trades": 0}
    df = pd.DataFrame(trades)
    per_date = df.groupby("signal")["net_r"].mean()
    boots = [per_date.sample(len(per_date), replace=True, random_state=int(rng.integers(1e9))).mean() for _ in range(500)]
    gross = df["gross_r"].mean()
    out = {
        "name": name, "strike_choice": strike_choice, "trades": int(len(df)), "independent_dates": int(per_date.size),
        "option_win_rate": round(float((df["net_r"] > 0).mean()), 4),
        "option_mean_r": round(float(df["net_r"].mean()), 4),
        "option_median_r": round(float(df["net_r"].median()), 4),
        "mean_r_90ci": [round(float(np.percentile(boots, 5)), 4), round(float(np.percentile(boots, 95)), 4)],
        "worst_trade_r": round(float(df["net_r"].min()), 4),
        "underlying_win_rate": round(float((df["underlying_ret"].dropna() > 0).mean()), 4),
        "underlying_mean_ret_pct": round(float(df["underlying_ret"].dropna().mean() * 100), 3),
        # Per-side cost (fraction of premium) that would bring the mean gross R to zero.
        "break_even_cost_per_side": round(float(gross / 2), 4),
        "by_year": {int(y): {"n": int(len(g)), "win": round(float((g["net_r"] > 0).mean()), 3),
                             "mean_r": round(float(g["net_r"].mean()), 3)}
                    for y, g in df.groupby(pd.to_datetime(df["entry"]).dt.year)},
        "by_regime": {},
    }
    ent = pd.to_datetime(df["entry"])
    for label, a, b in REGIMES:
        g = df[(ent >= a) & (ent < b)]
        if len(g):
            out["by_regime"][label] = {"n": int(len(g)), "win": round(float((g["net_r"] > 0).mean()), 3),
                                       "mean_r": round(float(g["net_r"].mean()), 3)}
    return out


def run() -> dict:
    from ..marketdata.categories import nifty500
    days = trading_days()
    syms = sorted({s for u in universe_by_day().values() for s in u})
    frames = {}
    for s in syms + ["NIFTY", "BANKNIFTY"]:
        try:
            df = _daily(s)
            if len(df) > 300:
                frames[s] = df
        except Exception:
            continue
    stock_frames = {s: f for s, f in frames.items() if s not in optionchain.CHAIN_SYMBOLS}
    n5 = nifty500()
    sectors = dict(zip(n5["symbol"], n5["industry"]))
    setups = [
        ("Momentum 12-1, top decile -> CE (monthly, 20 sessions)", sig_momentum(stock_frames), 20, False),
        ("Near 52-week high, top decile -> CE (monthly, 20 sessions)", sig_near_high(stock_frames), 20, False),
        ("Best sector momentum -> CE (monthly, 20 sessions)", sig_best_sector(stock_frames, sectors), 20, False),
        ("Turn of month NIFTY -> CE (4 sessions)", sig_tom("NIFTY"), 4, True),
        ("Turn of month BANKNIFTY -> CE (4 sessions)", sig_tom("BANKNIFTY"), 4, True),
        ("NR7 squeeze breakout NIFTY (3 sessions)", sig_nr7("NIFTY", frames["NIFTY"]), 3, True),
        ("NR7 squeeze breakout BANKNIFTY (3 sessions)", sig_nr7("BANKNIFTY", frames["BANKNIFTY"]), 3, True),
    ]
    results = [evaluate(f"{name} [{choice}]", sigs, hold, index, frames, strike_choice=choice)
               for name, sigs, hold, index in setups for choice in ("ITM", "ATM", "OTM")]
    out = {"data_days": len(days), "from": days[0].isoformat() if days else None,
           "to": days[-1].isoformat() if days else None, "results": results}
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    (OUT_DIR / "option_replay.json").write_text(json.dumps(out, indent=1, default=str))
    return out


if __name__ == "__main__":
    import warnings
    warnings.filterwarnings("ignore")
    res = run()
    print(f"Option data: {res['data_days']} days, {res['from']} .. {res['to']}\n")
    for r in res["results"]:
        if not r.get("trades"):
            print(f"{r['name']}: no trades"); continue
        print(f"{r['name']}\n   OPTION win {r['option_win_rate']:.0%} meanR {r['option_mean_r']:+.3f} (90% CI {r['mean_r_90ci']}) "
              f"median {r['option_median_r']:+.3f} worst {r['worst_trade_r']:+.2f} | n={r['trades']} dates={r['independent_dates']}"
              f"\n   UNDERLYING win {r['underlying_win_rate']:.0%} mean {r['underlying_mean_ret_pct']:+.2f}% | break-even cost/side {r['break_even_cost_per_side']:.1%}")
        for k, v in r["by_regime"].items():
            print(f"      {k}: n={v['n']} win {v['win']:.0%} meanR {v['mean_r']:+.3f}")
