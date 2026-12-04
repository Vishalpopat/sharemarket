"""Independent check of the discovered patterns with scikit-learn: year-by-year walk-forward.

For each test year Y, a gradient-boosted classifier is trained only on the years before Y (rolling
window), then scores every stock-day of Y blind. If the conditions carry real signal, the days the
model ranks highest should beat that year's base success rate in most years, counted by distinct days.

    python -m src.research.ml_walkforward
"""
from __future__ import annotations

import json
import logging
import time

import numpy as np
import pandas as pd

from .atoms import ATOMS
from .discover import OUT_DIR, PROFILES, build_dataset

log = logging.getLogger(__name__)
FIRST_TEST_YEAR = 2014
TRAIN_YEARS = 8          # rolling training window
MAX_TRAIN_ROWS = 400_000  # keeps memory modest
TOP_FRACTION = 0.05       # evaluate the top 5% of model scores in each test year


def run(group: str = "fno_stocks", profiles=("atr05x1_5d", "atr1x1_5d"), start_year: int = 2006) -> dict:
    from sklearn.ensemble import HistGradientBoostingClassifier

    ds = build_dataset(group)
    years = pd.DatetimeIndex(ds.dates.astype("datetime64[ns]")).year.to_numpy()
    keep = years >= start_year
    X = ds.atoms[keep].astype(np.uint8)
    yrs, dates = years[keep], ds.dates[keep]
    rng = np.random.default_rng(0)
    out = {"group": group, "features": list(ATOMS), "top_fraction": TOP_FRACTION, "results": {}}

    for pname in profiles:
        for d in (1, -1):
            valid, hit, r = (a[keep] for a in ds.outcomes[(pname, d)])
            rows = []
            for test_year in range(FIRST_TEST_YEAR, int(yrs.max()) + 1):
                tr = valid & (yrs < test_year) & (yrs >= test_year - TRAIN_YEARS)
                te = valid & (yrs == test_year)
                if tr.sum() < 5000 or te.sum() < 500:
                    continue
                tr_idx = np.flatnonzero(tr)
                if len(tr_idx) > MAX_TRAIN_ROWS:
                    tr_idx = rng.choice(tr_idx, MAX_TRAIN_ROWS, replace=False)
                t = time.time()
                clf = HistGradientBoostingClassifier(max_iter=200, learning_rate=0.05, max_leaf_nodes=31,
                                                     min_samples_leaf=200, l2_regularization=1.0,
                                                     early_stopping=False, random_state=0)
                clf.fit(X[tr_idx], hit[tr_idx])
                te_idx = np.flatnonzero(te)
                p = clf.predict_proba(X[te_idx])[:, 1]
                cut = np.quantile(p, 1 - TOP_FRACTION)
                top = te_idx[p >= cut]
                base = float(hit[te_idx].mean())
                # day-level: average outcome per distinct day among the top picks
                per_day = pd.Series(hit[top].astype(float)).groupby(dates[top]).mean()
                rows.append({
                    "year": test_year, "base_win_rate": round(base, 4),
                    "top_win_rate": round(float(hit[top].mean()), 4),
                    "top_day_win_rate": round(float(per_day.mean()), 4),
                    "top_avg_r": round(float(r[top].mean()), 4), "base_avg_r": round(float(r[te_idx].mean()), 4),
                    "top_trades": int(len(top)), "top_days": int(len(per_day)), "fit_seconds": round(time.time() - t, 1),
                })
                log.info("%s %s %+d %d: base %.1f%% top %.1f%% (per-day %.1f%%) avgR %+.2f n=%d days=%d",
                         group, pname, d, test_year, 100 * base, 100 * rows[-1]["top_win_rate"],
                         100 * rows[-1]["top_day_win_rate"], rows[-1]["top_avg_r"], len(top), len(per_day))
            beat = [x for x in rows if x["top_day_win_rate"] > x["base_win_rate"]]
            out["results"][f"{pname}|{'L' if d == 1 else 'S'}"] = {
                "profile": pname, "label": PROFILES[pname]["label"], "direction": d, "years": rows,
                "years_beating_base": f"{len(beat)}/{len(rows)}",
                "avg_top_win_rate": round(float(np.mean([x["top_win_rate"] for x in rows])), 4) if rows else None,
                "avg_base_win_rate": round(float(np.mean([x["base_win_rate"] for x in rows])), 4) if rows else None,
                "avg_top_r": round(float(np.mean([x["top_avg_r"] for x in rows])), 4) if rows else None,
            }
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    (OUT_DIR / f"ml_walkforward_{group}.json").write_text(json.dumps(out, indent=1))
    return out


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    res = run()
    for k, v in res["results"].items():
        print(f"{k:16s} years beating base {v['years_beating_base']:>6s} | avg top win {v['avg_top_win_rate']:.1%} "
              f"vs base {v['avg_base_win_rate']:.1%} | avg top R {v['avg_top_r']:+.3f}")
