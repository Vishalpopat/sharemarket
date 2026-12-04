"""Black-Scholes pricing (European, as NSE index and stock options are) plus greeks and implied vol."""
from __future__ import annotations

import math

RISK_FREE = 0.065  # approx. Indian 91-day T-bill yield


def _ncdf(x: float) -> float:
    return 0.5 * (1 + math.erf(x / math.sqrt(2)))


def _npdf(x: float) -> float:
    return math.exp(-0.5 * x * x) / math.sqrt(2 * math.pi)


def _d1d2(s: float, k: float, t: float, iv: float, r: float) -> tuple[float, float]:
    d1 = (math.log(s / k) + (r + 0.5 * iv * iv) * t) / (iv * math.sqrt(t))
    return d1, d1 - iv * math.sqrt(t)


def price(s: float, k: float, t: float, iv: float, cp: str, r: float = RISK_FREE) -> float:
    """t in years, iv as a fraction. cp = 'CE' or 'PE'."""
    if t <= 0 or iv <= 0:
        return max(0.0, s - k) if cp == "CE" else max(0.0, k - s)
    d1, d2 = _d1d2(s, k, t, iv, r)
    if cp == "CE":
        return s * _ncdf(d1) - k * math.exp(-r * t) * _ncdf(d2)
    return k * math.exp(-r * t) * _ncdf(-d2) - s * _ncdf(-d1)


def greeks(s: float, k: float, t: float, iv: float, cp: str, r: float = RISK_FREE) -> dict:
    if t <= 0 or iv <= 0:
        itm = (s > k) if cp == "CE" else (s < k)
        return {"delta": (1.0 if itm else 0.0) * (1 if cp == "CE" else -1), "gamma": 0.0, "theta_per_day": 0.0, "vega": 0.0}
    d1, d2 = _d1d2(s, k, t, iv, r)
    sqrt_t = math.sqrt(t)
    gamma = _npdf(d1) / (s * iv * sqrt_t)
    vega = s * _npdf(d1) * sqrt_t / 100  # per 1 vol point
    if cp == "CE":
        delta = _ncdf(d1)
        theta = -s * _npdf(d1) * iv / (2 * sqrt_t) - r * k * math.exp(-r * t) * _ncdf(d2)
    else:
        delta = _ncdf(d1) - 1
        theta = -s * _npdf(d1) * iv / (2 * sqrt_t) + r * k * math.exp(-r * t) * _ncdf(-d2)
    return {"delta": delta, "gamma": gamma, "theta_per_day": theta / 365, "vega": vega}


def implied_vol(premium: float, s: float, k: float, t: float, cp: str, r: float = RISK_FREE) -> float | None:
    lo, hi = 0.01, 3.0
    if premium <= price(s, k, t, lo, cp, r) or premium >= price(s, k, t, hi, cp, r):
        return None
    for _ in range(80):
        mid = (lo + hi) / 2
        if price(s, k, t, mid, cp, r) > premium:
            hi = mid
        else:
            lo = mid
    return (lo + hi) / 2
