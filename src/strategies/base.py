"""Strategy interface and the Signal it produces."""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import asdict, dataclass, field
from typing import Optional

import numpy as np
import pandas as pd

from .. import indicators as ind

LONG, SHORT = 1, -1


@dataclass
class Signal:
    strategy: str
    symbol: str
    style: str                  # "intraday" | "positional"
    interval: str
    direction: int              # +1 long (buy CE), -1 short (buy PE)
    bar_time: pd.Timestamp      # close of the bar that produced the signal
    bar_index: int
    entry: float                # trigger price (stop entry) or reference price (market entry)
    stop: float
    entry_type: str = "stop"    # "stop": fill when price trades through entry; "market": next bar open
    t1_r: float = 1.0           # targets as R multiples from the fill price
    t2_r: float = 2.0
    valid_bars: int = 3         # bars the entry trigger stays live
    max_hold_bars: int = 10
    regime: str = ""
    reasons: list[str] = field(default_factory=list)

    @property
    def risk(self) -> float:
        return abs(self.entry - self.stop)

    @property
    def target1(self) -> float:
        return self.entry + self.direction * self.t1_r * self.risk

    @property
    def target2(self) -> float:
        return self.entry + self.direction * self.t2_r * self.risk

    @property
    def side(self) -> str:
        return "LONG" if self.direction == LONG else "SHORT"

    def to_dict(self) -> dict:
        d = asdict(self)
        d["bar_time"] = self.bar_time.isoformat()
        d.update(side=self.side, risk=self.risk, target1=self.target1, target2=self.target2)
        return d


def add_regime(df: pd.DataFrame, vix: Optional[pd.Series] = None) -> pd.DataFrame:
    """Label each bar with a trend regime (up/down/range) and a volatility band (low/normal/high)."""
    out = df.copy()
    a = ind.adx(df)
    e50 = ind.ema(df["close"], 50)
    slope = e50 - e50.shift(5)
    trend = np.where((a["adx"] >= 20) & (df["close"] > e50) & (slope > 0), "up",
                     np.where((a["adx"] >= 20) & (df["close"] < e50) & (slope < 0), "down", "range"))
    out["trend"] = trend
    if vix is not None and not vix.empty:
        v = vix.copy()
        v.index = v.index.normalize()
        v = v[~v.index.duplicated(keep="last")].sort_index()
        # A session's VIX close is only known after the close, so every bar uses the previous session's value.
        prev = v.shift()
        dates = df.index.normalize()
        mapped = pd.Series(prev.reindex(dates.unique().union(prev.index)).ffill().reindex(dates).to_numpy(),
                           index=df.index)
        vol = np.where(mapped < 13, "lowvol", np.where(mapped > 18, "highvol", "normalvol"))
        out["vol"] = np.where(mapped.isna(), "unknownvol", vol)
    else:
        out["vol"] = "unknownvol"
    out["regime"] = out["trend"] + "|" + out["vol"]
    return out


def clamp_stop(entry: float, stop: float, atr: float, direction: int, lo: float = 0.5, hi: float = 2.5) -> float:
    """Keep the stop distance between lo and hi ATRs so one setup can't carry absurd or tiny risk."""
    dist = min(max(abs(entry - stop), lo * atr), hi * atr)
    return entry - direction * dist


class Strategy(ABC):
    name: str = "base"
    style: str = "positional"
    interval: str = "1d"
    description: str = ""
    min_bars: int = 60

    @abstractmethod
    def generate(self, df: pd.DataFrame, symbol: str) -> list[Signal]:
        """Scan every bar of `df` (already passed through add_regime) and return all signals.

        Implementations must only use information available at each bar's close.
        """

    def _signal(self, df: pd.DataFrame, i: int, symbol: str, direction: int, entry: float, stop: float,
                reasons: list[str], **kw) -> Optional[Signal]:
        if not np.isfinite(entry) or not np.isfinite(stop) or (entry - stop) * direction <= 0:
            return None
        return Signal(
            strategy=self.name, symbol=symbol, style=self.style, interval=self.interval,
            direction=int(direction), bar_time=df.index[i], bar_index=int(i), entry=float(entry), stop=float(stop),
            regime=str(df["regime"].iloc[i]) if "regime" in df else "", reasons=reasons, **kw,
        )
