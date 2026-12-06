"""Payoff analysis for an option position: legs, P&L curve at expiry and today, break-evens, max profit/loss.

Works for any set of same-expiry legs (a single option, a debit spread, a credit spread, a condor). Payoff at
expiry is piecewise linear between strikes, so break-evens and extremes are computed exactly from the kinks
and the slopes beyond the outer strikes (an unbounded slope means unlimited profit or loss). The "today"
curve reprices every leg with Black-Scholes at the given IV and time left, which shows how much of the move
the position would capture before expiry.
"""
from __future__ import annotations

import math
from dataclasses import asdict, dataclass

from . import price


@dataclass
class Leg:
    side: str          # "BUY" | "SELL"
    option_type: str   # "CE" | "PE"
    strike: float
    premium: float     # per unit
    qty: int           # units (lots x lot size)

    @property
    def sign(self) -> int:
        return 1 if self.side == "BUY" else -1


def _intrinsic(leg: Leg, s: float) -> float:
    return max(s - leg.strike, 0.0) if leg.option_type == "CE" else max(leg.strike - s, 0.0)


def expiry_pnl(legs: list[Leg], s: float) -> float:
    return sum(l.sign * (_intrinsic(l, s) - l.premium) * l.qty for l in legs)


def _slope_above(legs: list[Leg]) -> float:
    """d(P&L)/dS for S beyond the highest strike (calls only contribute)."""
    return sum(l.sign * l.qty for l in legs if l.option_type == "CE")


def analyse(legs: list[Leg], spot: float, iv: float, days_to_expiry: float, points: int = 81) -> dict:
    if not legs:
        raise ValueError("no legs")
    strikes = sorted({l.strike for l in legs})
    t = max(days_to_expiry, 0.0) / 365
    move = max(2.5 * iv * math.sqrt(max(t, 1 / 365)), 0.04)  # about +-2.5 sd, at least +-4%
    lo = max(min(spot * (1 - move), strikes[0] * 0.97), 0.01)
    hi = max(spot * (1 + move), strikes[-1] * 1.03)

    # Exact break-evens: payoff is linear between consecutive kinks; the last segment extends to infinity.
    kinks = [0.0, *strikes]
    breakevens: list[float] = []
    for a, b in zip(kinks, kinks[1:]):
        pa, pb = expiry_pnl(legs, a), expiry_pnl(legs, b)
        if pa == 0:
            breakevens.append(a)
        elif pa * pb < 0:
            breakevens.append(a + (b - a) * pa / (pa - pb))
    p_last, slope = expiry_pnl(legs, strikes[-1]), _slope_above(legs)
    if p_last == 0:
        breakevens.append(strikes[-1])
    elif slope and (-p_last / slope) > 0:
        breakevens.append(strikes[-1] - p_last / slope)
    breakevens = sorted({round(b, 2) for b in breakevens if b > 0})

    values = [expiry_pnl(legs, k) for k in kinks]
    max_profit = math.inf if slope > 0 else max(values + [p_last])
    max_loss = -math.inf if slope < 0 else min(values + [p_last])

    net_premium = -sum(l.sign * l.premium * l.qty for l in legs)  # + credit received, - debit paid
    if net_premium <= 0 and all(l.side == "BUY" for l in legs):
        capital, capital_note = -net_premium, "premium paid (the most you can lose)"
    elif math.isfinite(max_loss):
        capital, capital_note = max(-max_loss, -net_premium, 0.0), \
            "estimated: max loss of the defined-risk position; broker margin can differ"
    else:
        capital, capital_note = None, "unlimited risk: broker margin required (not estimated)"

    curve = []
    for i in range(points):
        s = lo + (hi - lo) * i / (points - 1)
        today = sum(l.sign * (price(s, l.strike, max(t, 0.5 / 365), iv, l.option_type) - l.premium) * l.qty
                    for l in legs) if iv > 0 else None
        curve.append({"s": round(s, 2), "expiry": round(expiry_pnl(legs, s), 2),
                      "today": None if today is None else round(today, 2)})

    def fin(x: float):
        return None if not math.isfinite(x) else round(x, 2)

    return {
        "legs": [asdict(l) for l in legs],
        "spot": round(spot, 2),
        "net_premium": round(net_premium, 2),
        "breakevens": breakevens,
        "max_profit": fin(max_profit), "max_profit_unlimited": math.isinf(max_profit),
        "max_loss": fin(max_loss), "max_loss_unlimited": math.isinf(max_loss),
        "capital": None if capital is None else round(capital, 2), "capital_note": capital_note,
        "days_to_expiry": round(days_to_expiry, 2), "iv": round(iv, 4),
        "curve": curve,
    }


def for_suggestion(opt: dict, spot: float) -> dict:
    """Payoff of the suggested single option and, when present, its debit-spread alternative (per 1 lot)."""
    qty = int(opt.get("lot_size") or 1)
    dte, iv, cp = float(opt.get("days_to_expiry") or 0), float(opt.get("iv") or 0), opt["option_type"]
    out = {"per": f"1 lot ({qty} units)",
           "single": analyse([Leg("BUY", cp, float(opt["strike"]), float(opt["premium_entry"]), qty)], spot, iv, dte)}
    sp = opt.get("spread")
    if sp and sp.get("sell_premium") is not None:
        out["spread"] = analyse([Leg("BUY", cp, float(sp["buy_strike"]), float(opt["premium_entry"]), qty),
                                 Leg("SELL", cp, float(sp["sell_strike"]), float(sp["sell_premium"]), qty)],
                                spot, iv, dte)
    return out
