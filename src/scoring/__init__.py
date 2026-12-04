"""Confidence = estimated win probability for a signal, taken from backtested trades.

Hierarchical shrinkage (empirical Bayes with a Beta prior):
    strategy-wide win rate (all symbols)  ->  this symbol  ->  this symbol in the current regime
Each level is pulled toward the level above it in proportion to how few trades it has, so a
regime bucket with 4 trades can't report "100%". The sample size behind each number is always
returned alongside it so the user can judge it.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable

import numpy as np

from ..backtest import Trade

PRIOR_STRENGTH = 20.0   # pseudo-trades: how hard a small sample is pulled toward its parent
BASE_PRIOR = 0.45       # neutral prior for a strategy with no history at all


def _shrink(wins: int, n: int, prior: float, k: float = PRIOR_STRENGTH) -> float:
    return (wins + k * prior) / (n + k)


@dataclass
class Confidence:
    probability: float          # 0..1, estimated chance the trade closes with R > 0
    expectancy_r: float         # shrunk average R per trade
    strategy_trades: int
    symbol_trades: int
    regime_trades: int
    raw_regime_win_rate: float | None

    @property
    def grade(self) -> str:
        p, e, n = self.probability, self.expectancy_r, self.symbol_trades
        if n < 15:
            return "Low sample"
        if p >= 0.6 and e >= 0.25:
            return "High"
        if p >= 0.5 and e > 0.05:
            return "Medium"
        return "Low"

    def to_dict(self) -> dict:
        return {
            "probability": round(self.probability, 3),
            "percent": round(100 * self.probability),
            "expectancy_r": round(self.expectancy_r, 3),
            "grade": self.grade,
            "strategy_trades": self.strategy_trades,
            "symbol_trades": self.symbol_trades,
            "regime_trades": self.regime_trades,
            "raw_regime_win_rate": None if self.raw_regime_win_rate is None else round(self.raw_regime_win_rate, 3),
        }


def _agg(trades: Iterable[Trade]) -> tuple[int, int, float]:
    rs = [t.r for t in trades]
    return sum(r > 0 for r in rs), len(rs), float(np.sum(rs)) if rs else 0.0


def estimate(strategy_trades: list[Trade], symbol: str, regime: str, direction: int | None = None) -> Confidence:
    """`strategy_trades` = every backtested trade of this strategy across all symbols."""
    pool = [t for t in strategy_trades if direction is None or t.direction == direction] or strategy_trades
    w0, n0, s0 = _agg(pool)
    p_strat = _shrink(w0, n0, BASE_PRIOR)
    e_strat = (s0 + PRIOR_STRENGTH * 0.0) / (n0 + PRIOR_STRENGTH)

    sym = [t for t in pool if t.symbol == symbol]
    w1, n1, s1 = _agg(sym)
    p_sym = _shrink(w1, n1, p_strat)
    e_sym = (s1 + PRIOR_STRENGTH * e_strat) / (n1 + PRIOR_STRENGTH)

    reg = [t for t in sym if t.regime == regime]
    w2, n2, s2 = _agg(reg)
    p_reg = _shrink(w2, n2, p_sym)
    e_reg = (s2 + PRIOR_STRENGTH * e_sym) / (n2 + PRIOR_STRENGTH)

    return Confidence(p_reg, e_reg, n0, n1, n2, (w2 / n2) if n2 else None)
