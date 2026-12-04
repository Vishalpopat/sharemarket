"""Numba-compiled core of the trade simulator (same rules as backtest.simulate's docstring).

Kept separate so the pure-Python fallback in backtest/__init__.py can run when numba is not installed.
"""
from __future__ import annotations

import numpy as np

try:
    from numba import njit
    HAVE_NUMBA = True
except ImportError:  # pragma: no cover - fallback path is tested by running without numba
    HAVE_NUMBA = False

    def njit(*a, **k):
        def wrap(f):
            return f
        return wrap(a[0]) if a and callable(a[0]) else wrap

# exit reason codes
NONE, STOP, BREAKEVEN, TARGET2, EOD, TIME = 0, 1, 2, 3, 4, 5
REASONS = {STOP: "stop", BREAKEVEN: "breakeven", TARGET2: "target2", EOD: "eod", TIME: "time"}


@njit(cache=True)
def simulate_core(o, h, l, c, day, minute, bar_index, direction, entry, stop, market_entry, intraday,
                  valid_bars, max_hold_bars, t1_r, t2_r, exit_minute):
    """Returns (ok, fill_i, fill, exit_i, exit_px, reason, hit_t1, realised_points, risk)."""
    n = o.shape[0]
    d = direction
    i0 = bar_index + 1
    if i0 >= n:
        return False, -1, 0.0, -1, 0.0, NONE, False, 0.0, 0.0

    fill_i = -1
    fill = 0.0
    if market_entry:
        if intraday and day[i0] != day[bar_index]:
            return False, -1, 0.0, -1, 0.0, NONE, False, 0.0, 0.0
        fill_i = i0
        fill = o[i0]
    else:
        end = min(n, i0 + valid_bars)
        for j in range(i0, end):
            if intraday and day[j] != day[bar_index]:
                return False, -1, 0.0, -1, 0.0, NONE, False, 0.0, 0.0
            if d == 1:
                if l[j] <= stop and h[j] < entry:
                    return False, -1, 0.0, -1, 0.0, NONE, False, 0.0, 0.0
                if h[j] >= entry:
                    fill_i = j
                    fill = max(o[j], entry)
                    break
            else:
                if h[j] >= stop and l[j] > entry:
                    return False, -1, 0.0, -1, 0.0, NONE, False, 0.0, 0.0
                if l[j] <= entry:
                    fill_i = j
                    fill = min(o[j], entry)
                    break
    if fill_i < 0:
        return False, -1, 0.0, -1, 0.0, NONE, False, 0.0, 0.0

    risk = (fill - stop) * d
    if risk <= 0:  # gapped through the stop on entry
        return False, -1, 0.0, -1, 0.0, NONE, False, 0.0, 0.0
    t1 = fill + d * t1_r * risk
    t2 = fill + d * t2_r * risk

    hit_t1 = False
    realised = 0.0
    cur_stop = stop
    last = min(n - 1, fill_i + max_hold_bars)
    fill_day = day[fill_i]
    for j in range(fill_i, n):
        if intraday and day[j] != fill_day:
            return True, fill_i, fill, j - 1, c[j - 1], EOD, hit_t1, realised, risk
        lo = l[j]
        hi = h[j]
        stop_hit = (lo <= cur_stop) if d == 1 else (hi >= cur_stop)
        if stop_hit:
            px = cur_stop
            if (d == 1 and o[j] < cur_stop) or (d == -1 and o[j] > cur_stop):
                px = o[j] if j != fill_i else cur_stop
            return True, fill_i, fill, j, px, (BREAKEVEN if hit_t1 else STOP), hit_t1, realised, risk
        if (not hit_t1) and ((hi >= t1) if d == 1 else (lo <= t1)):
            hit_t1 = True
            realised += 0.5 * (t1 - fill) * d
            cur_stop = fill
        if hit_t1 and ((hi >= t2) if d == 1 else (lo <= t2)):
            return True, fill_i, fill, j, t2, TARGET2, hit_t1, realised, risk
        if intraday and minute[j] >= exit_minute:
            return True, fill_i, fill, j, c[j], EOD, hit_t1, realised, risk
        if j >= last:
            return True, fill_i, fill, j, c[j], TIME, hit_t1, realised, risk
    # ran out of data: trade still open, don't count it
    return False, -1, 0.0, -1, 0.0, NONE, False, 0.0, 0.0


@njit(cache=True)
def supertrend_core(hl2, close, atr, mult):
    n = close.shape[0]
    upper = np.full(n, np.nan)
    lower = np.full(n, np.nan)
    direction = np.zeros(n)
    line = np.full(n, np.nan)
    for i in range(n):
        if np.isnan(atr[i]):
            continue
        ub = hl2[i] + mult * atr[i]
        lb = hl2[i] - mult * atr[i]
        if i == 0 or np.isnan(upper[i - 1]):
            upper[i] = ub
            lower[i] = lb
            direction[i] = 1
        else:
            upper[i] = ub if (ub < upper[i - 1] or close[i - 1] > upper[i - 1]) else upper[i - 1]
            lower[i] = lb if (lb > lower[i - 1] or close[i - 1] < lower[i - 1]) else lower[i - 1]
            if direction[i - 1] == 1:
                direction[i] = -1 if close[i] < lower[i] else 1
            else:
                direction[i] = 1 if close[i] > upper[i] else -1
        line[i] = lower[i] if direction[i] == 1 else upper[i]
    return line, direction


@njit(cache=True)
def atr_outcomes(o, h, l, c, atr, direction, k_target, k_stop, hold, cost_frac):
    """For every bar i: enter at bar i+1's open in `direction`, stop k_stop*ATR(i) away, target
    k_target*ATR(i) away, exit at the close of bar i+hold otherwise. Stop is assumed hit first if
    a bar touches both. Returns (valid, hit_target, r) where r is net of costs in units of the stop."""
    n = o.shape[0]
    valid = np.zeros(n, dtype=np.bool_)
    hit = np.zeros(n, dtype=np.bool_)
    r = np.zeros(n)
    for i in range(n - 1):
        a = atr[i]
        if not (a > 0):
            continue
        last = i + hold
        if last >= n:
            continue
        entry = o[i + 1]
        risk = k_stop * a
        stop = entry - direction * risk
        target = entry + direction * k_target * a
        exit_px = c[last]
        tgt = False
        for j in range(i + 1, last + 1):
            if direction == 1:
                if l[j] <= stop:
                    exit_px = stop if o[j] >= stop else o[j]
                    break
                if h[j] >= target:
                    exit_px = target if o[j] <= target else o[j]
                    tgt = True
                    break
            else:
                if h[j] >= stop:
                    exit_px = stop if o[j] <= stop else o[j]
                    break
                if l[j] <= target:
                    exit_px = target if o[j] >= target else o[j]
                    tgt = True
                    break
        valid[i] = True
        hit[i] = tgt
        r[i] = ((exit_px - entry) * direction - cost_frac * entry) / risk
    return valid, hit, r
