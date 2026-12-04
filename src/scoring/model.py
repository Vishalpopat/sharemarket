"""Signal-level confidence model: P(win) and expected R from the indicator readings at the signal bar.

One model per style (intraday / positional), pooled across strategies and symbols with a strategy term,
so it can learn e.g. "pullbacks with ADX > 25 and the daily trend aligned win more often".

Honesty rules:
- Regularisation strength and probability calibration are chosen on WALK-FORWARD out-of-sample
  predictions: train on older trades, predict newer ones, never the other way round.
- The reported quality (AUC, Brier skill, calibration by quintile) is out-of-sample only.
- If the model doesn't beat the plain historical win rate out of sample, `usable` is False and the
  engine falls back to the historical estimate instead of showing confident-looking noise.
"""
from __future__ import annotations

import math
from dataclasses import asdict, dataclass, field
from typing import Optional

import numpy as np

from ..backtest import Trade
from ..features import FEATURES, feature_names

LAMBDAS = (0.3, 1.0, 3.0, 10.0, 30.0, 100.0)
N_FOLDS = 5
MIN_TRAIN = 120
R_CLIP = (-1.5, 3.0)
Z_CLIP = 4.0


def _sigmoid(x):
    return 1.0 / (1.0 + np.exp(-np.clip(x, -30, 30)))


def _fit_logistic(X: np.ndarray, y: np.ndarray, lam: float, iters: int = 30) -> np.ndarray:
    """L2-regularised logistic regression by Newton/IRLS. Column 0 is the (unpenalised) intercept."""
    n, k = X.shape
    w = np.zeros(k)
    pen = np.full(k, lam)
    pen[0] = 0.0
    for _ in range(iters):
        p = _sigmoid(X @ w)
        g = X.T @ (p - y) + pen * w
        h = (X * (p * (1 - p))[:, None]).T @ X + np.diag(pen + 1e-9)
        step = np.linalg.solve(h, g)
        w -= step
        if np.max(np.abs(step)) < 1e-6:
            break
    return w


def _fit_ridge(X: np.ndarray, y: np.ndarray, lam: float) -> np.ndarray:
    k = X.shape[1]
    pen = np.full(k, lam)
    pen[0] = 0.0
    return np.linalg.solve(X.T @ X + np.diag(pen), X.T @ y)


def _auc(y: np.ndarray, p: np.ndarray) -> float:
    pos, neg = p[y == 1], p[y == 0]
    if len(pos) == 0 or len(neg) == 0:
        return float("nan")
    allv = np.concatenate([pos, neg])
    order = np.argsort(allv)
    sorted_v = allv[order]
    r = np.empty(len(allv))
    i = 0
    while i < len(sorted_v):
        j = i
        while j + 1 < len(sorted_v) and sorted_v[j + 1] == sorted_v[i]:
            j += 1
        r[order[i:j + 1]] = (i + j) / 2 + 1
        i = j + 1
    return float((r[: len(pos)].sum() - len(pos) * (len(pos) + 1) / 2) / (len(pos) * len(neg)))


def _platt(raw_logit: np.ndarray, y: np.ndarray) -> tuple[float, float]:
    """Fit p = sigmoid(a * logit + b) on out-of-sample predictions."""
    X = np.column_stack([np.ones_like(raw_logit), raw_logit])
    w = _fit_logistic(X, y, lam=1e-3)
    return float(w[1]), float(w[0])


@dataclass
class ConfidenceModel:
    style: str
    features: list[str]
    strategies: list[str]
    mean: list[float]
    std: list[float]
    coef: list[float]            # logistic: [intercept, features..., strategy dummies...]
    coef_r: list[float]          # ridge for expected R, same layout
    lam: float
    calib_a: float
    calib_b: float
    base_rate: float
    base_r: float
    n_train: int
    usable: bool
    metrics: dict = field(default_factory=dict)

    # ---------------------------------------------------------------- design matrix
    @staticmethod
    def _matrix(trades: list[Trade], feats: list[str], strategies: list[str], mean=None, std=None):
        raw = np.array([[np.nan if t.features.get(f) is None else t.features[f] for f in feats] for t in trades], dtype=float)
        if mean is None:
            mean = np.nanmean(raw, axis=0)
            std = np.nanstd(raw, axis=0)
        mean = np.where(np.isfinite(mean), mean, 0.0)
        std = np.where(np.isfinite(std) & (std > 1e-9), std, 1.0)
        z = np.clip((np.where(np.isfinite(raw), raw, mean) - mean) / std, -Z_CLIP, Z_CLIP)
        dummies = np.array([[1.0 if t.strategy == s else 0.0 for s in strategies] for t in trades]).reshape(len(trades), len(strategies))
        X = np.column_stack([np.ones(len(trades)), z, dummies])
        return X, mean, std

    # ---------------------------------------------------------------- training
    @classmethod
    def train(cls, trades: list[Trade], style: str) -> Optional["ConfidenceModel"]:
        trades = sorted([t for t in trades if t.features], key=lambda t: t.entry_time)
        if len(trades) < MIN_TRAIN + 50:
            return None
        feats = feature_names(style)
        # drop features that are always missing (e.g. volume on index-only lists)
        feats = [f for f in feats if sum(t.features.get(f) is not None for t in trades) >= 0.5 * len(trades)]
        strategies = sorted({t.strategy for t in trades})
        y = np.array([1.0 if t.r > 0 else 0.0 for t in trades])
        r = np.clip(np.array([t.r for t in trades]), *R_CLIP)

        # Walk-forward folds: train on everything before each test block.
        n = len(trades)
        edges = np.linspace(0, n, N_FOLDS + 2).astype(int)
        folds = [(edges[k], edges[k + 1]) for k in range(1, N_FOLDS + 1) if edges[k] >= MIN_TRAIN]

        best = None
        for lam in LAMBDAS:
            oos_logit, oos_y, oos_r, oos_pr, oos_base = [], [], [], [], []
            for lo, hi in folds:
                tr, te = trades[:lo], trades[lo:hi]
                Xtr, m, s = cls._matrix(tr, feats, strategies)
                Xte, _, _ = cls._matrix(te, feats, strategies, m, s)
                w = _fit_logistic(Xtr, y[:lo], lam)
                wr = _fit_ridge(Xtr, r[:lo], lam)
                oos_logit.append(Xte @ w)
                oos_pr.append(Xte @ wr)
                oos_y.append(y[lo:hi])
                oos_r.append(r[lo:hi])
                oos_base.append(np.full(hi - lo, y[:lo].mean()))
            L, Y = np.concatenate(oos_logit), np.concatenate(oos_y)
            p = _sigmoid(L)
            logloss = float(-np.mean(Y * np.log(p + 1e-9) + (1 - Y) * np.log(1 - p + 1e-9)))
            if best is None or logloss < best[0]:
                best = (logloss, lam, L, Y, np.concatenate(oos_r), np.concatenate(oos_pr), np.concatenate(oos_base))

        _, lam, L, Y, R, PR, BASE = best
        a, b = _platt(L, Y)
        p_cal = _sigmoid(a * L + b)
        metrics = cls._evaluate(p_cal, Y, R, PR, BASE)
        metrics["lambda"] = lam
        usable = (metrics["n_oos"] >= 100 and metrics["auc"] >= 0.55 and metrics["brier_skill"] > 0.0)

        X, m, s = cls._matrix(trades, feats, strategies)
        w = _fit_logistic(X, y, lam)
        wr = _fit_ridge(X, r, lam)
        return cls(style=style, features=feats, strategies=strategies, mean=m.tolist(), std=s.tolist(),
                   coef=w.tolist(), coef_r=wr.tolist(), lam=lam, calib_a=a, calib_b=b,
                   base_rate=float(y.mean()), base_r=float(np.mean([t.r for t in trades])), n_train=len(trades),
                   usable=bool(usable), metrics=metrics)

    @staticmethod
    def _evaluate(p: np.ndarray, y: np.ndarray, r: np.ndarray, pred_r: np.ndarray, base: np.ndarray) -> dict:
        brier = float(np.mean((p - y) ** 2))
        brier_base = float(np.mean((base - y) ** 2))
        q = np.quantile(p, [0.2, 0.4, 0.6, 0.8])
        bucket = np.searchsorted(q, p, side="right")
        quint = []
        for k in range(5):
            m = bucket == k
            if m.sum():
                quint.append({"bucket": k + 1, "n": int(m.sum()), "predicted": round(float(p[m].mean()), 3),
                              "actual_win_rate": round(float(y[m].mean()), 3), "avg_r": round(float(r[m].mean()), 3)})
        corr = float(np.corrcoef(pred_r, r)[0, 1]) if np.std(pred_r) > 0 else 0.0
        return {
            "n_oos": int(len(y)), "auc": round(_auc(y, p), 3), "brier": round(brier, 4),
            "brier_base": round(brier_base, 4), "brier_skill": round(1 - brier / brier_base, 4) if brier_base else 0.0,
            "oos_base_win_rate": round(float(y.mean()), 3), "pred_min": round(float(p.min()), 3),
            "pred_max": round(float(p.max()), 3), "quintiles": quint, "r_corr": round(corr, 3),
        }

    # ---------------------------------------------------------------- inference
    def _x(self, strategy: str, feats: dict) -> tuple[np.ndarray, np.ndarray]:
        raw = np.array([np.nan if feats.get(f) is None else feats[f] for f in self.features], dtype=float)
        mean, std = np.array(self.mean), np.array(self.std)
        z = np.clip((np.where(np.isfinite(raw), raw, mean) - mean) / std, -Z_CLIP, Z_CLIP)
        d = np.array([1.0 if strategy == s else 0.0 for s in self.strategies])
        return np.concatenate([[1.0], z, d]), raw

    def predict(self, strategy: str, feats: dict) -> dict:
        x, raw = self._x(strategy, feats)
        w = np.array(self.coef)
        logit = float(x @ w)
        cal = lambda L: float(_sigmoid(self.calib_a * L + self.calib_b))
        p = cal(logit)
        exp_r = float(x @ np.array(self.coef_r))

        drivers = []
        for j, f in enumerate(self.features):
            c = w[1 + j] * x[1 + j]
            if not np.isfinite(raw[j]) or abs(c) < 1e-6:
                continue
            delta = p - cal(logit - c)  # what this reading adds vs an average reading
            drivers.append({"feature": f, "label": FEATURES[f][0], "value": round(float(raw[j]), 2),
                            "impact": round(delta, 4)})
        drivers.sort(key=lambda d: abs(d["impact"]), reverse=True)
        return {"probability": p, "expectancy_r": exp_r, "drivers": drivers[:6]}

    # ---------------------------------------------------------------- persistence
    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "ConfidenceModel":
        return cls(**d)


def importance(model: ConfidenceModel) -> list[dict]:
    """Standardised coefficients: how much a 1-std move in each feature shifts the log-odds of winning."""
    out = [{"feature": f, "label": FEATURES[f][0], "weight": round(model.coef[1 + j], 4)}
           for j, f in enumerate(model.features)]
    return sorted(out, key=lambda d: abs(d["weight"]), reverse=True)
