"""Turn an underlying Signal into a concrete option-buying trade: contract, premium levels and size."""
from __future__ import annotations

import calendar
import math
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import Optional

import numpy as np
import pandas as pd

from ..brokers.base import OptionChain
from ..marketdata import universe
from ..strategies.base import Signal
from . import greeks, implied_vol, price

NO_0DTE_AFTER = time(13, 0)


def _tick(price: float, tick: float = 0.05) -> float:
    """NSE option premiums move in ₹0.05 steps."""
    return round(round(price / tick) * tick, 2)


# ------------------------------------------------------------------ expiries

def _last_weekday(year: int, month: int, weekday: int) -> date:
    d = date(year, month, calendar.monthrange(year, month)[1])
    while d.weekday() != weekday:
        d -= timedelta(days=1)
    return d


def upcoming_expiries(u: universe.Underlying, today: date, count: int = 6) -> list[date]:
    """Rule-based expiry calendar. Exchange holidays can move an expiry a day earlier; the broker
    instrument master is the source of truth once connected."""
    out: list[date] = []
    if u.weekly_expiry:
        d = today + timedelta(days=(u.expiry_weekday - today.weekday()) % 7)
        while len(out) < count:
            out.append(d)
            d += timedelta(days=7)
    else:
        y, m = today.year, today.month
        while len(out) < count:
            e = _last_weekday(y, m, u.expiry_weekday)
            if e >= today:
                out.append(e)
            m += 1
            if m > 12:
                y, m = y + 1, 1
    return out


def choose_expiry(u: universe.Underlying, sig: Signal, now: datetime, allow_0dte: bool = False) -> date:
    today = now.date()
    exps = upcoming_expiries(u, today)
    if sig.style == "intraday":
        for e in exps:
            if e == today and (not allow_0dte and now.time() >= NO_0DTE_AFTER):
                continue
            return e
    # positional: max hold ~10 sessions (~14 calendar days) plus a week of buffer against theta.
    min_days = 21 if sig.max_hold_bars >= 8 else 12
    for e in exps:
        if (e - today).days >= min_days:
            return e
    return exps[-1]


# ------------------------------------------------------------------ contract + levels

@dataclass
class OptionTrade:
    underlying: str
    option_type: str
    strike: float
    expiry: str
    days_to_expiry: float
    iv: float
    iv_source: str
    lot_size: int
    premium_entry: float
    premium_stop: float
    premium_t1: float
    premium_t2: float
    delta: float
    theta_per_day: float
    lots: Optional[int]
    capital_required: Optional[float]
    max_loss: Optional[float]
    notes: list[str]

    def to_dict(self) -> dict:
        return self.__dict__.copy()


def historical_vol(close: pd.Series, n: int = 20, periods_per_year: int = 252) -> float:
    r = np.log(close / close.shift()).dropna().tail(n)
    return float(r.std() * math.sqrt(periods_per_year)) if len(r) > 5 else float("nan")


def estimate_iv(u: universe.Underlying, daily_close: pd.Series, vix: Optional[float]) -> tuple[float, str]:
    hv = historical_vol(daily_close)
    if u.kind == "INDEX":
        base = (vix or 14.0) / 100
        if u.symbol == "NIFTY":
            return base, "India VIX"
        # Other indices trade at a premium to NIFTY IV; use the larger of VIX-scaled and realised vol.
        est = max(base * 1.15, hv * 1.1 if np.isfinite(hv) else 0)
        return est, "estimated (VIX-scaled / realised vol)"
    if np.isfinite(hv):
        return max(hv * 1.15, 0.18), "estimated (20d realised vol x1.15)"
    return 0.30, "default 30%"


def map_signal(sig: Signal, spot: float, daily_close: pd.Series, vix: Optional[float], now: datetime,
               capital: float, risk_pct: float, chain: Optional[OptionChain] = None,
               lot_size_override: Optional[int] = None, allow_0dte: bool = False) -> OptionTrade:
    u = universe.get(sig.symbol)
    notes: list[str] = []
    cp = "CE" if sig.direction == 1 else "PE"

    step = u.strike_step or universe.stock_strike_step(spot)
    atm = round(spot / step) * step
    # Intraday: ATM for maximum gamma. Positional: one strike ITM for higher delta and less theta.
    strike = atm if sig.style == "intraday" else atm - sig.direction * step

    expiry = choose_expiry(u, sig, now, allow_0dte)
    if chain is not None:
        expiry = chain.expiry
    close_dt = datetime.combine(expiry, time(15, 30))
    dte = max((close_dt - now.replace(tzinfo=None)).total_seconds() / 86400, 0.05)
    t = dte / 365

    iv, iv_src = None, ""
    if chain is not None:
        q = next((q for q in chain.quotes if q.strike == strike and q.option_type == cp), None)
        if q:
            iv = q.iv or implied_vol(q.ltp, spot, strike, t, cp)
            iv_src = "option chain"
            if q.oi is not None and q.oi < 1000:
                notes.append("Low open interest at this strike: check liquidity")
    if iv is None:
        iv, iv_src = estimate_iv(u, daily_close, vix)
        notes.append("Premiums are model estimates (no live option chain); check the actual quote before entry")

    # Reprice SL/targets after the time they typically take to play out.
    elapsed_days = 0.1 if sig.style == "intraday" else 3.0
    t_later = max(t - elapsed_days / 365, 0.5 / 365)
    p_entry = price(sig.entry, strike, t, iv, cp)
    p_stop = price(sig.stop, strike, t_later, iv, cp)
    p_t1 = price(sig.target1, strike, t_later, iv, cp)
    p_t2 = price(sig.target2, strike, t_later, iv, cp)
    g = greeks(sig.entry, strike, t, iv, cp)

    lot = lot_size_override or u.lot_size
    lots = cap = max_loss = None
    if lot:
        risk_per_lot = max(p_entry - p_stop, 0.01) * lot
        lots = int((capital * risk_pct) // risk_per_lot)
        cap = round(lots * p_entry * lot, 2)
        max_loss = round(lots * risk_per_lot, 2)
        if lots == 0:
            notes.append(f"Risk per lot (Rs {risk_per_lot:,.0f}) exceeds your per-trade risk budget")
        elif cap > capital:
            lots = int(capital // (p_entry * lot))
            cap = round(lots * p_entry * lot, 2)
            max_loss = round(lots * risk_per_lot, 2)
            notes.append("Lots capped by available capital")
    else:
        notes.append("Lot size unknown until the broker instrument master is loaded")

    if dte < 2 and sig.style == "positional":
        notes.append("Close to expiry: theta decay is steep")

    return OptionTrade(
        underlying=sig.symbol, option_type=cp, strike=float(strike), expiry=expiry.isoformat(),
        days_to_expiry=round(dte, 2), iv=round(iv, 4), iv_source=iv_src, lot_size=lot,
        premium_entry=_tick(p_entry), premium_stop=_tick(p_stop),
        premium_t1=_tick(p_t1), premium_t2=_tick(p_t2),
        delta=round(g["delta"], 3), theta_per_day=round(g["theta_per_day"], 2),
        lots=lots, capital_required=cap, max_loss=max_loss, notes=notes,
    )
