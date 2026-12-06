"""Choose the option structure for a directional view, and check the strike's liquidity.

- IV rank (percentile of ATM IV over the last year, from NSE end-of-day option-chain history):
  rich IV (>= 60th percentile) -> prefer a debit spread (buy the chosen strike, sell one near target 2),
  which cuts the cost of expensive premium and IV crush; otherwise a plain option is fine.
- Liquidity: the chosen strike's open interest and volume in the latest NSE EOD file. Untraded or thin
  strikes are flagged and the nearest well-traded strike is suggested.
"""
from __future__ import annotations

import logging
import math
from datetime import date, datetime, time
from typing import Optional

import pandas as pd

from . import payoff, price
from ..marketdata import optionchain, universe

log = logging.getLogger(__name__)

RICH_IV_RANK = 0.60
MIN_OI_LOTS = {"index": 500, "stock": 50}


def iv_rank(symbol: str) -> Optional[float]:
    try:
        oc = optionchain.for_symbol(symbol)
    except Exception:
        return None
    if oc is None or oc.empty or "iv_rank" not in oc:
        return None
    v = oc["iv_rank"].dropna()
    return float(v.iloc[-1]) if len(v) else None


def _latest_chain(symbol: str) -> tuple[Optional[date], pd.DataFrame]:
    index = symbol in optionchain.CHAIN_SYMBOLS
    days = optionchain.chain_days() if index else optionchain.stock_chain_days()
    recent = [d for d in days[-5:] if (date.today() - d).days <= 10]
    for d in reversed(recent):
        ch = optionchain.load_chain(d) if index else optionchain.load_stock_chain(d)
        ch = ch[ch["symbol"] == symbol] if len(ch) else ch
        if len(ch):
            return d, ch
    return None, pd.DataFrame()


def liquidity(symbol: str, option_type: str, strike: float, lot: int) -> dict:
    """OI and volume at this strike (any listed expiry) in the latest EOD file, and a liquid alternative."""
    d, ch = _latest_chain(symbol)
    if ch.empty:
        return {"checked": False, "note": "no option-chain data from the last 10 days yet"}
    side = ch[ch["cp"] == option_type]
    at = side[side["strike"] == strike]
    oi = float(at["oi"].sum()) if len(at) else 0.0
    vol = float(at["volume"].sum()) if len(at) else 0.0
    kind = "index" if symbol in optionchain.CHAIN_SYMBOLS else "stock"
    lot = lot or 1
    ok = vol > 0 and oi >= MIN_OI_LOTS[kind] * lot
    out = {"checked": True, "as_of": d.isoformat(), "oi": oi, "volume": vol, "liquid": ok}
    if not ok and len(side):
        near = side.assign(dist=(side["strike"] - strike).abs())
        near = near[(near["volume"] > 0)].sort_values(["dist", "oi"], ascending=[True, False])
        if len(near):
            alt = near.iloc[0]
            out["alternative_strike"] = float(alt["strike"])
            out["note"] = (f"Strike {strike:g} looks thin (OI {oi:,.0f}, volume {vol:,.0f} on {d}); "
                           f"nearest traded strike is {alt['strike']:g}")
        else:
            out["note"] = f"Strike {strike:g} had no trades on {d}"
    return out


def enhance(opt: dict, sig, now: datetime) -> dict:
    """Add IV rank, a debit-spread alternative when IV is rich, and a liquidity check to an option suggestion."""
    sym = opt["underlying"]
    rank = iv_rank(sym)
    opt["iv_rank"] = None if rank is None else round(rank, 3)
    cp = opt["option_type"]
    d = 1 if cp == "CE" else -1
    step = universe.get(sym).strike_step or universe.stock_strike_step(opt["strike"])
    # short leg at (or just beyond) target 2, on the strike grid
    short_strike = math.ceil(sig.target2 / step) * step if d == 1 else math.floor(sig.target2 / step) * step
    if (short_strike - opt["strike"]) * d > 0:
        exp_dt = datetime.combine(date.fromisoformat(opt["expiry"]), time(15, 30))
        t = max((exp_dt - now.replace(tzinfo=None)).total_seconds() / (365 * 86400), 1 / 365)
        short_px = price(sig.entry, short_strike, t, opt["iv"], cp)
        debit = max(opt["premium_entry"] - short_px, 0.05)
        width = abs(short_strike - opt["strike"])
        opt["spread"] = {"buy_strike": opt["strike"], "sell_strike": float(short_strike),
                         "debit": round(debit, 2), "max_profit": round(width - debit, 2),
                         "sell_premium": round(opt["premium_entry"] - debit, 2),
                         "cost_saving_pct": round(1 - debit / opt["premium_entry"], 3) if opt["premium_entry"] else None}
    rich = rank is not None and rank >= RICH_IV_RANK
    opt["structure"] = "debit_spread" if (rich and opt.get("spread")) else "single_option"
    opt["structure_reason"] = (
        f"IV rank {rank:.0%}: options are expensive, so a debit spread costs less and suffers less IV crush"
        if opt["structure"] == "debit_spread" else
        (f"IV rank {rank:.0%}: premiums are not expensive, a single option is fine" if rank is not None
         else "IV rank unknown (no option-chain history yet)"))
    try:
        opt["payoff"] = payoff.for_suggestion(opt, sig.entry)
    except Exception as e:  # advisory; never drop the suggestion
        log.info("payoff for %s failed: %s", sym, e)
    liq = liquidity(sym, cp, opt["strike"], opt.get("lot_size") or 0)
    opt["liquidity"] = liq
    if liq.get("checked") and not liq.get("liquid") and liq.get("note"):
        opt["notes"] = list(opt.get("notes", [])) + [liq["note"]]
    return opt
