"""What the real-NSE-premium option replay (data/research/option_replay.json) says about each setup.

Used to tell the user, next to every suggestion, whether buying the option for this setup actually made
money on real settlement prices after costs, or whether the edge only existed in the underlying.
"""
from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path
from typing import Optional

FILE = Path(__file__).resolve().parents[2] / "data" / "research" / "option_replay.json"

# replay result names -> (setup key, symbol or "stocks")
_PATTERNS = [
    (r"^Momentum 12-1", "momentum_12_1", "stocks"),
    (r"^Near 52-week high", "near_52w_high", "stocks"),
    (r"^Best sector momentum", "best_sector", "stocks"),
    (r"^Turn of month (NIFTY|BANKNIFTY)", "turn_of_month", None),
    (r"^NR7 squeeze breakout (NIFTY|BANKNIFTY)", "nr7_squeeze_breakout", None),
]


@lru_cache(maxsize=1)
def _load(mtime: float) -> dict:
    raw = json.loads(FILE.read_text())
    out: dict = {}
    for r in raw.get("results", []):
        if not r.get("trades"):
            continue
        name = r["name"]
        for pat, key, sym in _PATTERNS:
            m = re.match(pat, name)
            if m:
                symbol = sym or m.group(1)
                out.setdefault((key, symbol), {})[r.get("strike_choice", "ITM")] = {
                    "mean_r": r["option_mean_r"], "win_rate": r["option_win_rate"], "ci90": r["mean_r_90ci"],
                    "trades": r["trades"], "dates": r["independent_dates"],
                    "underlying_mean_ret_pct": r["underlying_mean_ret_pct"],
                }
                break
    return out


def replay(setup: str, symbol: str) -> Optional[dict]:
    """Per-strike replay stats for a setup on this symbol (indices) or on stocks generally."""
    if not FILE.exists():
        return None
    data = _load(FILE.stat().st_mtime)
    return data.get((setup, symbol)) or data.get((setup, "stocks"))


def verdict(setup: str, symbol: str, is_index: bool) -> Optional[dict]:
    """A check dict for the suggestion's checks list, or None if the setup was not replayed."""
    r = replay(setup, symbol if is_index else "stocks")
    if r is None:
        if setup in ("turn_of_month", "nr7_squeeze_breakout") and not is_index:
            return {"type": "replay", "level": "warn",
                    "message": "No real-premium evidence for this setup on stock options (it was verified on NIFTY/"
                               "BANKNIFTY options only); trade the stock or skip"}
        return None
    best_key = max(r, key=lambda k: r[k]["mean_r"])
    best = r[best_key]
    parts = ", ".join(f"{k} {v['mean_r']:+.2f}R" for k, v in sorted(r.items()))
    band = "2%" if is_index else "5%"
    if best["ci90"][0] > 0:
        return {"type": "replay", "level": "info",
                "message": f"Real NSE option prices 2011-2026, after costs: {parts} per trade over {best['dates']} "
                           f"independent dates (best: {best_key}, 90% range {best['ci90'][0]:+.2f} to {best['ci90'][1]:+.2f}R; "
                           f"ITM/OTM = strike {band} in/out of the money, held the setup's sessions)"}
    if best["mean_r"] > 0:
        return {"type": "replay", "level": "warn",
                "message": f"Real NSE option prices: {parts} per trade; positive but not statistically clear "
                           f"({best['dates']} dates)"}
    return {"type": "replay", "level": "warn",
            "message": f"Buying this option LOST money on real NSE prices after costs ({parts}); the edge was in the "
                       f"underlying (+{best['underlying_mean_ret_pct']:.1f}% per trade). Consider the stock/future or skip"}
