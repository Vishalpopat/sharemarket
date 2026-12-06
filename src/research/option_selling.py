"""Defined-risk index option-selling backtests on real NSE settlement prices.

Setups (from the GPT/Gemini research notes, tested rather than assumed):
1. NIFTY monthly put credit spread: last session of month, sell ~2% OTM put, buy ~5% OTM put, expiry with
   30-65 days, hold 20 sessions (or exit 5 sessions before expiry).
2. NIFTY / BANKNIFTY weekly iron condor: 4 sessions before each weekly (non-monthly) expiry, sell ~1% OTM
   put and call, buy ~3% OTM wings; exit at the session before expiry.
3. Same condor, only when India VIX > its 1-year median AND > 20-day realised vol (Gemini's VRP filter).
4. Max-pain pinning condor (flagged weak): 2 sessions before expiry, spot within 0.5% of max pain, VIX < 15;
   sell the call/put OI walls, buy wings ~1% further; exit at the session before expiry.

Pricing and costs per leg and side: settlement price; slippage max(1% of premium, Rs 0.50); fees 0.06%;
STT on every sale of an option at the rate in force (sold legs at entry, long wings at exit).
Each leg must have traded on the entry day. Exit at the exit day's settlement (intrinsic if missing).
R = net P&L / maximum loss (wing width - net credit). Win = net P&L > 0.
"""
from __future__ import annotations

import bisect
import json
import math
from datetime import date
from typing import Optional

import numpy as np
import pandas as pd

from ..marketdata import optionchain
from ..marketdata.store import load_cached
from .discover import OUT_DIR
from .option_replay import REGIMES, _chain, stt_rate

SLIP_PCT, SLIP_MIN, FEES = 0.01, 0.50, 0.0006


def index_days() -> list[date]:
    return optionchain.chain_days()


def _after(days: list[date], d: date, n: int) -> Optional[date]:
    i = bisect.bisect_left(days, d) + n
    return days[i] if 0 <= i < len(days) else None


def _legs_on(day: date, symbol: str, expiry: date) -> pd.DataFrame:
    ch = _chain(day, True)
    if ch.empty:
        return ch
    return ch[(ch["symbol"] == symbol) & (ch["expiry"].dt.date == expiry)]


def _pick(c: pd.DataFrame, cp: str, target: float, traded_only: bool = True) -> Optional[pd.Series]:
    s = c[(c["cp"] == cp) & (c["settle"] > 0)]
    if traded_only:
        s = s[s["volume"] > 0]
    if s.empty:
        return None
    return s.iloc[(s["strike"] - target).abs().argsort().iloc[0]]


def _exit_price(symbol: str, day: date, expiry: date, strike: float, cp: str) -> Optional[float]:
    c = _legs_on(day, symbol, expiry)
    if c.empty:
        return None
    r = c[(c["strike"] == strike) & (c["cp"] == cp)]
    spot = float(c["spot"].dropna().iloc[0]) if c["spot"].notna().any() else None
    intrinsic = max(0.0, (spot - strike) if cp == "CE" else (strike - spot)) if spot else None
    if len(r) and r["settle"].iloc[0] > 0:
        px = float(r["settle"].iloc[0])
        return max(px, intrinsic * 0.98) if intrinsic is not None else px
    return intrinsic


def _slip(px: float) -> float:
    return max(px * SLIP_PCT, SLIP_MIN)


def simulate_spread(symbol: str, entry: date, exit_: date, expiry: date, legs: list[tuple[str, float, int]]) -> Optional[dict]:
    """legs = [(cp, target_strike, +1 buy / -1 sell)]. Returns trade dict or None if any leg can't be priced."""
    c = _legs_on(entry, symbol, expiry)
    if c.empty:
        return None
    chosen = []
    for cp, target, side in legs:
        row = _pick(c, cp, target)
        if row is None:
            return None
        chosen.append((cp, float(row["strike"]), side, float(row["settle"])))
    # one strike per leg; long wings must sit beyond the short strikes (a wing that landed on the wrong side
    # of its short strike, because only a different strike traded, is not the intended structure)
    if len({(cp, k) for cp, k, _, _ in chosen}) < len(chosen):
        return None
    for cp in ("PE", "CE"):
        shorts = [k for c_, k, side, _ in chosen if c_ == cp and side == -1]
        longs = [k for c_, k, side, _ in chosen if c_ == cp and side == 1]
        if shorts and longs and (min(longs) >= max(shorts) if cp == "PE" else max(longs) <= min(shorts)):
            return None
    gross_credit = sum(-side * px for _, _, side, px in chosen)
    if gross_credit <= 0:
        return None
    entry_cost = sum(_slip(px) + FEES * px + (stt_rate(entry) * px if side == -1 else 0) for _, _, side, px in chosen)
    exits = []
    for cp, k, side, px in chosen:
        x = _exit_price(symbol, exit_, expiry, k, cp)
        if x is None:
            return None
        exits.append(x)
    exit_value = sum(side * x for (_, _, side, _), x in zip(chosen, exits))  # long - short value at exit
    exit_cost = sum(_slip(x) + FEES * x + (stt_rate(exit_) * x if side == 1 else 0)
                    for (_, _, side, _), x in zip(chosen, exits))
    net = gross_credit + exit_value - entry_cost - exit_cost
    puts = sorted(k for cp, k, _, _ in chosen if cp == "PE")
    calls = sorted(k for cp, k, _, _ in chosen if cp == "CE")
    width = max((puts[-1] - puts[0]) if len(puts) == 2 else 0, (calls[-1] - calls[0]) if len(calls) == 2 else 0)
    max_loss = width - gross_credit
    if max_loss <= 0 or gross_credit / width > 0.6:  # OTM short strikes cannot fairly earn > 60% of the width: stale legs
        return None
    spot = float(c["spot"].dropna().iloc[0])
    return {"symbol": symbol, "entry": entry.isoformat(), "exit": exit_.isoformat(), "expiry": expiry.isoformat(),
            "spot": spot, "legs": [{"cp": cp, "strike": k, "side": side, "entry_px": px, "exit_px": round(x, 2)}
                                   for (cp, k, side, px), x in zip(chosen, exits)],
            "credit": round(gross_credit, 2), "width": width, "net_pnl_points": round(net, 2),
            "r": round(net / max_loss, 4), "credit_to_width": round(gross_credit / width, 3)}


# ------------------------------------------------------------------ expiry helpers

def expiries_on(day: date, symbol: str) -> list[date]:
    ch = _chain(day, True)
    if ch.empty:
        return []
    return sorted({e.date() for e in ch.loc[ch["symbol"] == symbol, "expiry"].unique()})


def is_monthly(e: date, all_exp: list[date]) -> bool:
    same_month = [x for x in all_exp if x.year == e.year and x.month == e.month]
    return e == max(same_month)


# ------------------------------------------------------------------ setups

def monthly_put_spread(symbol: str = "NIFTY") -> list[dict]:
    days = index_days()
    out = []
    for i, d in enumerate(days):
        if i + 1 < len(days) and days[i + 1].month == d.month:
            continue  # only the last session of each month
        exps = expiries_on(d, symbol)
        monthly = [e for e in exps if is_monthly(e, exps) and 30 <= (e - d).days <= 65]
        if not monthly:
            continue
        e = monthly[0]
        x = _after(days, d, 20)
        pre = [y for y in days if y < e]
        if len(pre) >= 5:
            x = min(x, pre[-5]) if x else pre[-5]
        if not x or x <= d:
            continue
        c = _legs_on(d, symbol, e)
        if c.empty:
            continue
        s = float(c["spot"].dropna().iloc[0])
        t = simulate_spread(symbol, d, x, e, [("PE", s * 0.98, -1), ("PE", s * 0.95, +1)])
        if t:
            out.append(t)
    return out


def weekly_condor(symbol: str, vix_filter: bool = False) -> list[dict]:
    days = index_days()
    vix = load_cached("INDIAVIX", "1d")["close"]
    vix.index = vix.index.tz_localize(None).normalize() if vix.index.tz is not None else vix.index.normalize()
    px = load_cached(symbol, "1d")["close"]
    px.index = px.index.tz_localize(None).normalize() if px.index.tz is not None else px.index.normalize()
    hv20 = np.log(px / px.shift()).rolling(20).std() * math.sqrt(252) * 100
    vix_med = vix.rolling(252, min_periods=120).median()
    seen, out = set(), []
    for d in days:
        exps = expiries_on(d, symbol)
        for e in exps:
            if e in seen or is_monthly(e, exps):
                continue
            entry = _after(days, e, -4)
            exit_ = _after(days, e, -1)
            if entry is None or exit_ is None or entry != d or exit_ <= entry:
                continue
            seen.add(e)
            if vix_filter:
                ts = pd.Timestamp(_after(days, entry, -1) or entry)  # signal at the previous close
                v, med, hv = vix.get(ts), vix_med.get(ts), hv20.get(ts)
                if v is None or not (np.isfinite(med) and np.isfinite(hv)) or not (v > med and v > hv):
                    continue
            c = _legs_on(entry, symbol, e)
            if c.empty:
                continue
            s = float(c["spot"].dropna().iloc[0])
            t = simulate_spread(symbol, entry, exit_, e, [("PE", s * 0.99, -1), ("PE", s * 0.97, +1),
                                                          ("CE", s * 1.01, -1), ("CE", s * 1.03, +1)])
            if t:
                out.append(t)
    return out


def weekly_structure(symbol: str, legs_fn) -> list[dict]:
    """Any structure on weekly (non-monthly) expiries, entered 4 sessions before expiry, exited the session
    before. legs_fn(spot) -> [(cp, target_strike, side)]."""
    days = index_days()
    seen, out = set(), []
    for d in days:
        exps = expiries_on(d, symbol)
        for e in exps:
            if e in seen or is_monthly(e, exps):
                continue
            entry, exit_ = _after(days, e, -4), _after(days, e, -1)
            if entry != d or exit_ is None or exit_ <= entry:
                continue
            seen.add(e)
            c = _legs_on(entry, symbol, e)
            if c.empty:
                continue
            t = simulate_spread(symbol, entry, exit_, e, legs_fn(float(c["spot"].dropna().iloc[0])))
            if t:
                out.append(t)
    return out


def max_pain_pin(symbol: str = "NIFTY") -> list[dict]:
    days = index_days()
    summ = optionchain.for_symbol(symbol)
    vix = load_cached("INDIAVIX", "1d")["close"]
    vix.index = vix.index.tz_localize(None).normalize() if vix.index.tz is not None else vix.index.normalize()
    seen, out = set(), []
    for d in days:
        for e in expiries_on(d, symbol):
            if e in seen:
                continue
            entry, exit_ = _after(days, e, -2), _after(days, e, -1)
            if entry != d or exit_ is None or exit_ <= entry:
                continue
            seen.add(e)
            ts = pd.Timestamp(entry)
            if ts not in summ.index or not (vix.get(ts, 99) < 15):
                continue
            row = summ.loc[ts]
            spot, mp, cw, pw = row["spot"], row["max_pain"], row["call_wall"], row["put_wall"]
            if not all(np.isfinite([spot, mp, cw, pw])) or abs(spot - mp) / spot >= 0.005:
                continue
            if not (1.003 <= cw / spot <= 1.02 and 0.98 <= pw / spot <= 0.997):
                continue
            t = simulate_spread(symbol, entry, exit_, e, [("PE", pw, -1), ("PE", pw * 0.99, +1),
                                                          ("CE", cw, -1), ("CE", cw * 1.01, +1)])
            if t:
                out.append(t)
    return out


# ------------------------------------------------------------------ evaluation

def evaluate(name: str, trades: list[dict]) -> dict:
    if not trades:
        return {"name": name, "trades": 0}
    df = pd.DataFrame(trades)
    rng = np.random.default_rng(0)
    boots = [df["r"].sample(len(df), replace=True, random_state=int(rng.integers(1e9))).mean() for _ in range(500)]
    out = {
        "name": name, "trades": int(len(df)), "win_rate": round(float((df["r"] > 0).mean()), 4),
        "mean_r": round(float(df["r"].mean()), 4), "median_r": round(float(df["r"].median()), 4),
        "mean_r_90ci": [round(float(np.percentile(boots, 5)), 4), round(float(np.percentile(boots, 95)), 4)],
        "worst_r": round(float(df["r"].min()), 4), "best_r": round(float(df["r"].max()), 4),
        "avg_credit_to_width": round(float(df["credit_to_width"].mean()), 3),
        "break_even_win_rate": round(float(1 - df["credit_to_width"].mean()), 3),
        "from": df["entry"].min(), "to": df["entry"].max(),
        "by_year": {int(y): {"n": int(len(g)), "win": round(float((g["r"] > 0).mean()), 3), "mean_r": round(float(g["r"].mean()), 3)}
                    for y, g in df.groupby(pd.to_datetime(df["entry"]).dt.year)},
        "by_regime": {},
        "worst_trades": df.nsmallest(3, "r")[["entry", "expiry", "spot", "r"]].to_dict("records"),
    }
    ent = pd.to_datetime(df["entry"])
    for label, a, b in REGIMES:
        g = df[(ent >= a) & (ent < b)]
        if len(g):
            out["by_regime"][label] = {"n": int(len(g)), "win": round(float((g["r"] > 0).mean()), 3),
                                       "mean_r": round(float(g["r"].mean()), 3)}
    return out


def run() -> dict:
    days = index_days()
    results = [
        evaluate("NIFTY monthly put credit spread (sell 2% / buy 5% OTM, 20 sessions)", monthly_put_spread("NIFTY")),
        evaluate("NIFTY weekly iron condor (+/-1% short, +/-3% wings, E-4 to E-1)", weekly_condor("NIFTY")),
        evaluate("NIFTY weekly iron condor + VIX filter (VIX > 1y median and > HV20)", weekly_condor("NIFTY", True)),
        evaluate("BANKNIFTY weekly iron condor (+/-1% / +/-3%)", weekly_condor("BANKNIFTY")),
        evaluate("NIFTY max-pain pinning condor (DTE 2, VIX < 15) [weak evidence]", max_pain_pin("NIFTY")),
        evaluate("NIFTY weekly PUT credit spread (sell 1% / buy 3% OTM)",
                 weekly_structure("NIFTY", lambda s: [("PE", s * 0.99, -1), ("PE", s * 0.97, +1)])),
        evaluate("NIFTY weekly CALL credit spread (sell 1% / buy 3% OTM)",
                 weekly_structure("NIFTY", lambda s: [("CE", s * 1.01, -1), ("CE", s * 1.03, +1)])),
        evaluate("NIFTY weekly wide condor (+/-2% short, +/-4% wings)",
                 weekly_structure("NIFTY", lambda s: [("PE", s * 0.98, -1), ("PE", s * 0.96, +1),
                                                      ("CE", s * 1.02, -1), ("CE", s * 1.04, +1)])),
    ]
    out = {"data_days": len(days), "from": days[0].isoformat() if days else None,
           "to": days[-1].isoformat() if days else None, "results": results}
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    (OUT_DIR / "option_selling.json").write_text(json.dumps(out, indent=1, default=str))
    return out


if __name__ == "__main__":
    import warnings
    warnings.filterwarnings("ignore")
    res = run()
    print(f"Index chain data: {res['data_days']} days, {res['from']} .. {res['to']}\n")
    for r in res["results"]:
        if not r.get("trades"):
            print(f"{r['name']}: no trades\n"); continue
        print(f"{r['name']}\n   n={r['trades']} ({r['from']}..{r['to']}) win {r['win_rate']:.0%} (break-even ~{r['break_even_win_rate']:.0%}) "
              f"meanR {r['mean_r']:+.3f} 90%CI {r['mean_r_90ci']} median {r['median_r']:+.3f} worst {r['worst_r']:+.2f} best {r['best_r']:+.2f}")
        for k, v in r["by_regime"].items():
            print(f"      {k}: n={v['n']} win {v['win']:.0%} meanR {v['mean_r']:+.3f}")
        print()
