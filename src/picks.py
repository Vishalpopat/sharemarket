"""Monthly ranked picks: cross-sectional setups that rank every F&O stock against the others.

Confirmed on NSE data in both 2006-15 and 2016-26 (underlying moves; see data/research/gpt_setups.json):
- 12-1 month momentum, top decile -> CE
- Close nearest its 52-week high, top decile -> CE
- Strongest sector by 6-month return -> CE on its stocks
Rankings are taken at the latest month-end close and held for ~20 sessions, as in the research.
Only the bullish side is offered: the bearish mirror of each lost money in our tests.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Optional

import numpy as np
import pandas as pd

from . import indicators as ind
from .marketdata import universe
from .marketdata.store import drop_incomplete_bar, load_cached

RESEARCH = Path(__file__).resolve().parents[1] / "data" / "research"
HOLD_SESSIONS = 20

SETUPS = {
    "momentum_12_1": {"label": "12-1 month momentum (top 10%)", "research_key": "GPT #1 momentum top decile -> CE",
                      "why": "Stocks that rose most over the past year (skipping the last month) tend to keep outperforming"},
    "near_52w_high": {"label": "Nearest to 52-week high (top 10%)", "research_key": "GPT #3 near 52-week high top decile -> CE",
                      "why": "Stocks trading close to their 52-week high tend to keep outperforming (anchoring to the old high)"},
    "best_sector": {"label": "Strongest sector, 6-month (all its stocks)", "research_key": "GPT #7 industry momentum best sector -> CE",
                    "why": "Sector momentum: news diffuses across related firms, so leading sectors tend to keep leading"},
}


def _research_stats() -> dict:
    p = RESEARCH / "gpt_setups.json"
    if not p.exists():
        return {}
    raw = json.loads(p.read_text())
    out = {}
    for key, meta in SETUPS.items():
        r = raw.get(meta["research_key"])
        if r and r.get("2016_2026", {}).get("trades"):
            recent, old = r["2016_2026"], r.get("2006_2015", {})
            out[key] = {"win_rate": recent["win_rate"], "avg_ret_pct": recent["avg_ret_pct"],
                        "months": recent["days"], "years_positive": r.get("years_positive"),
                        "older_win_rate": old.get("win_rate"), "older_avg_ret_pct": old.get("avg_ret_pct")}
    return out


def _frames(symbols: list[str], source: str) -> dict[str, pd.DataFrame]:
    out = {}
    for s in symbols:
        df = drop_incomplete_bar(load_cached(s, "1d", source), "1d")
        if len(df) >= 260:
            out[s] = df
    return out


def last_month_end(frames: dict[str, pd.DataFrame]) -> Optional[pd.Timestamp]:
    ref = max(frames.values(), key=len).index
    if len(ref) == 0:
        return None
    naive = ref.tz_localize(None) if ref.tz is not None else ref
    months = naive.to_period("M")
    s = pd.Series(ref, index=ref)
    ends = s.groupby(months).tail(1)
    # the current month's last bar so far is not a month-end until the month is over
    this_month = pd.Timestamp.now().to_period("M")
    complete = [t for t, m in zip(ends, ends.index.tz_localize(None).to_period("M") if ends.index.tz is not None
                                   else ends.index.to_period("M")) if m < this_month]
    return complete[-1] if complete else None


def compute(symbols: list[str], source: str = "yahoo") -> dict:
    from .marketdata.categories import nifty500
    frames = _frames(symbols, source)
    if not frames:
        return {"as_of": None, "picks": []}
    me = last_month_end(frames)
    if me is None:
        return {"as_of": None, "picks": []}
    n5 = nifty500()
    sectors = dict(zip(n5["symbol"], n5["industry"]))

    rows = []
    for s, df in frames.items():
        if me not in df.index:
            continue
        i = df.index.get_loc(me)
        c = df["close"]
        if i < 252:
            continue
        rows.append({
            "symbol": s, "i": i,
            "momentum_12_1": float(c.iloc[i - 21] / c.iloc[i - 252] - 1),
            "near_52w_high": float(c.iloc[i] / c.iloc[i - 251: i + 1].max()),
            "ret_6m": float(c.iloc[i] / c.iloc[i - 126] - 1),
            "sector": sectors.get(s),
        })
    if len(rows) < 20:
        return {"as_of": me.date().isoformat(), "picks": []}
    table = pd.DataFrame(rows)
    picks: dict[str, list[str]] = {}
    for key in ("momentum_12_1", "near_52w_high"):
        top = table.sort_values([key, "symbol"], ascending=[False, True]).head(max(1, len(table) // 10))
        for s in top["symbol"]:
            picks.setdefault(s, []).append(key)
    sec = table.dropna(subset=["sector"]).groupby("sector")["ret_6m"].agg(["mean", "size"])
    sec = sec[sec["size"] >= 5].sort_values("mean", ascending=False)
    best_sector = sec.index[0] if len(sec) else None
    if best_sector:
        for s in table.loc[table["sector"] == best_sector, "symbol"]:
            picks.setdefault(s, []).append("best_sector")

    stats = _research_stats()
    days_held = int((frames[next(iter(frames))].index > me).sum())
    out = []
    for s, keys in picks.items():
        df = frames[s]
        row = table.loc[table["symbol"] == s].iloc[0]
        spot = float(df["close"].iloc[-1])
        atr = float(ind.atr(df).iloc[-1])
        out.append({
            "symbol": s, "setups": keys, "setup_labels": [SETUPS[k]["label"] for k in keys],
            "reasons": [SETUPS[k]["why"] for k in keys], "sector": row["sector"],
            "momentum_12_1_pct": round(row["momentum_12_1"] * 100, 1), "pct_of_52w_high": round(row["near_52w_high"] * 100, 1),
            "ret_6m_pct": round(row["ret_6m"] * 100, 1), "spot": spot, "atr": atr,
            "research": {k: stats.get(k) for k in keys},
            "lot_size": universe.get(s).lot_size or None,
        })
    # Stocks in several lists first, then by momentum
    out.sort(key=lambda p: (-len(p["setups"]), -p["momentum_12_1_pct"]))
    return {"as_of": me.date().isoformat(), "sessions_since": days_held, "hold_sessions": HOLD_SESSIONS,
            "best_sector": best_sector, "universe_size": int(len(table)), "picks": out,
            "research": stats, "setups": {k: v["label"] for k, v in SETUPS.items()}}
