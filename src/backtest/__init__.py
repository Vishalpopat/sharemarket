"""Event-driven backtester on underlying candles.

Rules (kept deliberately conservative):
- A signal is generated at a bar's close and can only fill on later bars (no lookahead).
- "market" entries fill at the next bar's open; "stop" entries fill when price trades through the
  trigger within `valid_bars`, at the worse of trigger and open (gaps hurt us). If the stop is hit
  before the trigger, the setup is cancelled.
- If a bar touches both the stop and a target, the stop is assumed to have hit first.
- Half the position exits at T1 and the stop moves to breakeven; the rest exits at T2, at the time
  limit, or at 15:15 for intraday trades.
- Costs: a round-trip slippage + charges allowance, expressed as a fraction of price.
- One open trade per strategy+symbol at a time.

Results are in R (multiples of initial risk on the underlying). Option P&L also depends on theta and
IV, which this does not replay; see options.mapper for how R translates to premium.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import time
from typing import Iterable, Optional

import numpy as np
import pandas as pd

from .. import features, kernels
from ..strategies.base import Signal, Strategy, add_regime

INTRADAY_EXIT = time(15, 15)
COST_FRACTION = {"INDEX": 0.0003, "EQ": 0.0006}  # round trip, as a fraction of the underlying price


@dataclass
class Trade:
    strategy: str
    symbol: str
    direction: int
    regime: str
    signal_time: str
    entry_time: str
    exit_time: str
    entry: float
    stop: float
    exit: float
    r: float
    exit_reason: str
    bars_held: int
    hit_t1: bool
    style: str = ""
    features: dict = field(default_factory=dict)  # indicator readings at the signal bar (see src/features.py)

    @property
    def win(self) -> bool:
        return self.r > 0


class Bars:
    """Plain numpy views of a candle frame, built once per frame. The simulator loops over these;
    reading pandas values one at a time (and boxing a Timestamp per bar) was the main CPU cost."""
    __slots__ = ("o", "h", "l", "c", "day", "minute", "index", "n")

    def __init__(self, df: pd.DataFrame):
        self.o, self.h, self.l, self.c = (df[k].to_numpy(dtype=float) for k in ("open", "high", "low", "close"))
        idx = df.index
        local = idx.tz_localize(None) if idx.tz is not None else idx  # wall-clock IST
        self.day = local.normalize().asi8 // 86_400_000_000_000      # session number
        self.minute = local.hour.to_numpy() * 60 + local.minute.to_numpy()
        self.index = idx
        self.n = len(df)


_EXIT_MINUTE = INTRADAY_EXIT.hour * 60 + INTRADAY_EXIT.minute


def simulate(df, sig: Signal, cost_frac: float) -> Optional[Trade]:
    """Simulate one signal. `df` may be a candle DataFrame or a prebuilt Bars (faster in loops).
    Uses the numba-compiled kernel when available, else the identical pure-Python loop below."""
    b = df if isinstance(df, Bars) else Bars(df)
    if kernels.HAVE_NUMBA:
        ok, fill_i, fill, exit_i, exit_px, reason, hit_t1, realised, risk = kernels.simulate_core(
            b.o, b.h, b.l, b.c, b.day, b.minute, sig.bar_index, sig.direction, float(sig.entry), float(sig.stop),
            sig.entry_type == "market", sig.style == "intraday", sig.valid_bars, sig.max_hold_bars,
            float(sig.t1_r), float(sig.t2_r), _EXIT_MINUTE)
        if not ok:
            return None
        pnl = realised + (0.5 if hit_t1 else 1.0) * (exit_px - fill) * sig.direction - cost_frac * fill
        idx = b.index
        t = Trade(
            strategy=sig.strategy, symbol=sig.symbol, direction=sig.direction, regime=sig.regime,
            signal_time=idx[sig.bar_index].isoformat(), entry_time=idx[fill_i].isoformat(),
            exit_time=idx[exit_i].isoformat(), entry=float(fill), stop=float(sig.stop), exit=float(exit_px),
            r=float(pnl / risk), exit_reason=kernels.REASONS[reason], bars_held=int(exit_i - fill_i), hit_t1=bool(hit_t1),
        )
        t._exit_i = int(exit_i)
        return t
    return _simulate_py(b, sig, cost_frac)


def _simulate_py(b: "Bars", sig: Signal, cost_frac: float) -> Optional[Trade]:
    o, h, l, c, day, minute, n = b.o, b.h, b.l, b.c, b.day, b.minute, b.n
    d = sig.direction
    intraday = sig.style == "intraday"
    i0 = sig.bar_index + 1
    if i0 >= n:
        return None

    # ---- fill ----
    fill_i, fill = None, None
    if sig.entry_type == "market":
        fill_i, fill = i0, o[i0]
        if intraday and day[i0] != day[sig.bar_index]:
            return None
    else:
        for j in range(i0, min(n, i0 + sig.valid_bars)):
            if intraday and day[j] != day[sig.bar_index]:
                return None
            if d == 1:
                if l[j] <= sig.stop and h[j] < sig.entry:
                    return None
                if h[j] >= sig.entry:
                    fill_i, fill = j, max(o[j], sig.entry)
                    break
            else:
                if h[j] >= sig.stop and l[j] > sig.entry:
                    return None
                if l[j] <= sig.entry:
                    fill_i, fill = j, min(o[j], sig.entry)
                    break
    if fill_i is None:
        return None

    stop = sig.stop
    risk = (fill - stop) * d
    if risk <= 0:  # gapped through the stop on entry
        return None
    t1 = fill + d * sig.t1_r * risk
    t2 = fill + d * sig.t2_r * risk

    # ---- manage ----
    hit_t1 = False
    realised = 0.0  # in price points, per full position
    cur_stop = stop
    exit_px, exit_i, reason = None, None, None
    last = min(n - 1, fill_i + sig.max_hold_bars)
    fill_day = day[fill_i]
    for j in range(fill_i, n):
        if intraday and day[j] != fill_day:
            exit_px, exit_i, reason = c[j - 1], j - 1, "eod"
            break
        lo, hi = l[j], h[j]
        stop_hit = (lo <= cur_stop) if d == 1 else (hi >= cur_stop)
        if stop_hit:
            px = cur_stop
            # gap through the stop fills at the open
            if (d == 1 and o[j] < cur_stop) or (d == -1 and o[j] > cur_stop):
                px = o[j] if j != fill_i else cur_stop
            exit_px, exit_i, reason = px, j, ("breakeven" if hit_t1 else "stop")
            break
        if not hit_t1 and ((hi >= t1) if d == 1 else (lo <= t1)):
            hit_t1 = True
            realised += 0.5 * (t1 - fill) * d
            cur_stop = fill
        if hit_t1 and ((hi >= t2) if d == 1 else (lo <= t2)):
            exit_px, exit_i, reason = t2, j, "target2"
            break
        if intraday and minute[j] >= _EXIT_MINUTE:
            exit_px, exit_i, reason = c[j], j, "eod"
            break
        if j >= last:
            exit_px, exit_i, reason = c[j], j, "time"
            break
    if exit_px is None:  # ran out of data: trade still open, don't count it
        return None

    remaining = 0.5 if hit_t1 else 1.0
    pnl = realised + remaining * (exit_px - fill) * d
    pnl -= cost_frac * fill
    idx = b.index
    t = Trade(
        strategy=sig.strategy, symbol=sig.symbol, direction=d, regime=sig.regime,
        signal_time=idx[sig.bar_index].isoformat(), entry_time=idx[fill_i].isoformat(),
        exit_time=idx[exit_i].isoformat(), entry=float(fill), stop=float(stop), exit=float(exit_px),
        r=float(pnl / risk), exit_reason=reason, bars_held=int(exit_i - fill_i), hit_t1=hit_t1,
    )
    t._exit_i = exit_i  # bar index of the exit, used to skip overlapping signals
    return t


def _simulate_all(signals: list[Signal], data: pd.DataFrame, cost: float, ff: Optional[pd.DataFrame] = None,
                  confluence: Optional[dict] = None) -> list[Trade]:
    bars = Bars(data)
    fa = features.FeatureArrays(ff) if ff is not None else None
    trades: list[Trade] = []
    busy_until = -1  # one open trade per strategy+symbol: skip signals until the last trade's exit bar
    for sig in sorted(signals, key=lambda s: s.bar_index):
        if sig.bar_index <= busy_until:
            continue
        t = simulate(bars, sig, cost)
        if t:
            t.style = sig.style
            if fa is not None:
                t.features = features.signal_features(fa, sig.bar_index, sig.direction, sig.risk, sig.style,
                                                      (confluence or {}).get((sig.strategy, sig.bar_index), 0))
            busy_until = t.__dict__.pop("_exit_i")
            trades.append(t)
    return trades


def run(strategy: Strategy, df: pd.DataFrame, symbol: str, kind: str = "INDEX",
        vix: Optional[pd.Series] = None) -> list[Trade]:
    """Backtest one strategy (no features). Use run_all for feature-tagged trades."""
    if len(df) < strategy.min_bars:
        return []
    data = add_regime(df, vix)
    return _simulate_all(strategy.generate(data, symbol), data, COST_FRACTION.get(kind, COST_FRACTION["EQ"]))


def run_all(strategies: Iterable[Strategy], frames: dict[str, pd.DataFrame], symbol: str, kind: str = "INDEX",
            vix: Optional[pd.Series] = None) -> dict[str, list[Trade]]:
    """Backtest several strategies on one symbol, sharing indicator work, and tag every trade with the
    indicator features at its signal bar plus how many other strategies agreed (confluence)."""
    cost = COST_FRACTION.get(kind, COST_FRACTION["EQ"])
    by_interval: dict[str, list[Strategy]] = {}
    for s in strategies:
        by_interval.setdefault(s.interval, []).append(s)
    out: dict[str, list[Trade]] = {}
    for interval, strats in by_interval.items():
        df = frames.get(interval)
        if df is None or df.empty:
            continue
        data = add_regime(df, vix)
        ff = features.frame_features(data, frames.get("1d") if interval != "1d" else None, vix)
        sigs = {s.name: (s.generate(data, symbol) if len(data) >= s.min_bars else []) for s in strats}
        conf = features.confluence_counts(sigs)
        for s in strats:
            out[s.name] = _simulate_all(sigs[s.name], data, cost, ff, conf)
    return out


# ------------------------------------------------------------------ stats

def stats(trades: Iterable[Trade]) -> dict:
    trades = list(trades)
    n = len(trades)
    if n == 0:
        return {"trades": 0}
    r = np.array([t.r for t in trades])
    wins = r[r > 0]
    losses = r[r <= 0]
    equity = np.cumsum(r)
    dd = float((np.maximum.accumulate(np.concatenate([[0], equity]))[1:] - equity).max())
    return {
        "trades": n,
        "wins": int((r > 0).sum()),
        "win_rate": float((r > 0).mean()),
        "avg_r": float(r.mean()),
        "expectancy_r": float(r.mean()),
        "avg_win_r": float(wins.mean()) if len(wins) else 0.0,
        "avg_loss_r": float(losses.mean()) if len(losses) else 0.0,
        "profit_factor": float(wins.sum() / -losses.sum()) if losses.sum() < 0 else float("inf"),
        "total_r": float(r.sum()),
        "max_drawdown_r": dd,
        "t1_hit_rate": float(np.mean([t.hit_t1 for t in trades])),
        "avg_bars_held": float(np.mean([t.bars_held for t in trades])),
    }


def report(trades: list[Trade]) -> dict:
    """Overall, recent (last 30% of trades: a stability check), by regime and by direction."""
    trades = sorted(trades, key=lambda t: t.entry_time)
    cut = int(len(trades) * 0.7)
    by_regime: dict[str, list[Trade]] = {}
    for t in trades:
        by_regime.setdefault(t.regime, []).append(t)
    return {
        "overall": stats(trades),
        "recent": stats(trades[cut:]),
        "long": stats(t for t in trades if t.direction == 1),
        "short": stats(t for t in trades if t.direction == -1),
        "by_regime": {k: stats(v) for k, v in sorted(by_regime.items())},
        "equity_curve": [{"time": t.exit_time, "r": round(t.r, 3)} for t in trades],
    }


def trade_dicts(trades: list[Trade]) -> list[dict]:
    return [asdict(t) | {"win": t.win} for t in trades]
