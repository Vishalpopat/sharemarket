"""Pattern discovery: mine AND-combinations of atoms (up to 3) for setups with a high success rate,
then keep only those that hold up on later data the search never saw.

Pipeline
1. Dataset: one row per symbol-day (daily bars), atoms at the close, and outcomes of trading the next
   open in each direction under each trade profile (ATR stop/target, max hold).
2. Discovery: every rule is scored on the EARLIER part of history only, by the Wilson 95% lower bound
   of its success rate (penalises small samples), requiring a clear lift over the base rate.
3. Validation: the shortlisted rules are evaluated on the LATER part of history. A binomial test against
   that period's base rate, Bonferroni-corrected for the number of rules shortlisted, decides
   "validated" vs "promising" vs "rejected".
Rules using option-chain atoms (data from Jul 2024) are split within the option-chain window.
"""
from __future__ import annotations

import itertools
import json
import logging
import math
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

import numpy as np
import pandas as pd

from .. import indicators as ind
from ..marketdata import optionchain, universe
from ..marketdata.store import drop_incomplete_bar, load_cached
from .atoms import ATOMS, EXCLUSIVE_GROUPS, OC_ATOMS, atom_frame

try:
    from numba import njit, prange
except ImportError:  # pragma: no cover
    njit = None

log = logging.getLogger(__name__)
OUT_DIR = Path(__file__).resolve().parents[2] / "data" / "research"

PROFILES = {
    "atr05x1_5d": {"label": "high win-rate: target 0.5 ATR / stop 1 ATR, up to 5 days", "k_target": 0.5, "k_stop": 1.0, "hold": 5},
    "atr1x1_5d": {"label": "target 1 ATR / stop 1 ATR, up to 5 days", "k_target": 1.0, "k_stop": 1.0, "hold": 5},
    "atr2x1_10d": {"label": "target 2 ATR / stop 1 ATR, up to 10 days", "k_target": 2.0, "k_stop": 1.0, "hold": 10},
}
GROUPS = {
    "indices": ["NIFTY", "BANKNIFTY", "FINNIFTY", "MIDCPNIFTY", "SENSEX"],
    "fno_stocks": None,  # filled from the NSE F&O list
}
COST = {"indices": 0.0003, "fno_stocks": 0.0006}
DISC_FRACTION = 0.70      # first 70% of dates = discovery, rest = validation
OC_DISC_FRACTION = 0.60
SHORTLIST = 150           # per profile x direction
PRESCREEN = 1500          # candidates re-ranked at day level before shortlisting
MIN_DISC_DAYS = {"indices": 30, "fno_stocks": 40}
FDR = 0.10
WARMUP = 210              # bars needed before atoms (200 EMA etc.) are meaningful


# ------------------------------------------------------------------ dataset

@dataclass
class Dataset:
    group: str
    symbols: np.ndarray          # symbol per row
    dates: np.ndarray            # datetime64[D] per row
    atoms: np.ndarray            # (rows, n_atoms) bool
    oc_defined: np.ndarray       # bool per row
    outcomes: dict               # (profile, direction) -> (valid, hit, r)
    latest: dict                 # symbol -> (date, atoms bool vector) for the last bar


def build_dataset(group: str, source: str = "yahoo", symbols: Optional[list[str]] = None) -> Dataset:
    from ..marketdata.categories import fno_stocks
    syms = symbols or GROUPS[group] or sorted(fno_stocks())
    nifty = load_cached("NIFTY", "1d", source)
    vix = load_cached("INDIAVIX", "1d", source)
    vix = vix["close"] if len(vix) else None
    oc_all = optionchain.load_summary()
    from ..kernels import atr_outcomes

    rows_sym, rows_date, rows_atoms, rows_oc = [], [], [], []
    outs = {(p, d): ([], [], []) for p in PROFILES for d in (1, -1)}
    latest = {}
    for sym in syms:
        df = drop_incomplete_bar(load_cached(sym, "1d", source), "1d")
        if len(df) < WARMUP + 60:
            continue
        oc = optionchain.for_symbol(sym) if len(oc_all) else None
        A = atom_frame(df, sym, nifty, vix, oc)
        a = ind.atr(df).to_numpy(dtype=float)
        o, h, l, c = (df[k].to_numpy(dtype=float) for k in ("open", "high", "low", "close"))
        keep = slice(WARMUP, None)
        rows_sym.append(np.full(len(df) - WARMUP, sym, dtype=object))
        rows_date.append(df.index.tz_localize(None).normalize().to_numpy()[keep].astype("datetime64[D]")
                         if df.index.tz is not None else df.index.normalize().to_numpy()[keep].astype("datetime64[D]"))
        rows_atoms.append(A.to_numpy()[keep])
        rows_oc.append(A.attrs["oc_defined"][keep])
        for pname, p in PROFILES.items():
            for d in (1, -1):
                v, hit, r = atr_outcomes(o, h, l, c, a, d, p["k_target"], p["k_stop"], p["hold"], COST[group])
                outs[(pname, d)][0].append(v[keep])
                outs[(pname, d)][1].append(hit[keep])
                outs[(pname, d)][2].append(r[keep])
        latest[sym] = (df.index[-1].date().isoformat(), A.to_numpy()[-1])
    if not rows_sym:
        raise ValueError(f"no cached daily data for group {group}")
    return Dataset(
        group=group, symbols=np.concatenate(rows_sym), dates=np.concatenate(rows_date),
        atoms=np.vstack(rows_atoms), oc_defined=np.concatenate(rows_oc),
        outcomes={k: tuple(np.concatenate(x) for x in v) for k, v in outs.items()}, latest=latest,
    )


# ------------------------------------------------------------------ bitsets + compiled counting

def _pack(b: np.ndarray) -> np.ndarray:
    """bool array -> uint64 words."""
    pad = (-len(b)) % 64
    bits = np.packbits(np.concatenate([b, np.zeros(pad, dtype=bool)]).astype(np.uint8), bitorder="little")
    return bits.view(np.uint64)


if njit is not None:
    @njit(cache=True)
    def _popcount64(x):
        x = x - ((x >> np.uint64(1)) & np.uint64(0x5555555555555555))
        x = (x & np.uint64(0x3333333333333333)) + ((x >> np.uint64(2)) & np.uint64(0x3333333333333333))
        x = (x + (x >> np.uint64(4))) & np.uint64(0x0F0F0F0F0F0F0F0F)
        return (x * np.uint64(0x0101010101010101)) >> np.uint64(56)

    @njit(parallel=True, cache=True)
    def _count_combos(atom_bits, combos, mask_bits):
        """counts[c, m] = popcount(AND of combo c's atoms AND mask m)."""
        n_c = combos.shape[0]
        n_m = mask_bits.shape[0]
        n_w = atom_bits.shape[1]
        out = np.zeros((n_c, n_m), dtype=np.int64)
        for ci in prange(n_c):
            a0, a1, a2 = combos[ci, 0], combos[ci, 1], combos[ci, 2]
            for w in range(n_w):
                x = atom_bits[a0, w]
                if a1 >= 0:
                    x &= atom_bits[a1, w]
                if a2 >= 0:
                    x &= atom_bits[a2, w]
                if x == 0:
                    continue
                for m in range(n_m):
                    y = x & mask_bits[m, w]
                    if y != 0:
                        out[ci, m] += _popcount64(y)
        return out
else:  # pragma: no cover
    def _count_combos(atom_bits, combos, mask_bits):
        out = np.zeros((combos.shape[0], mask_bits.shape[0]), dtype=np.int64)
        for ci, (a0, a1, a2) in enumerate(combos):
            x = atom_bits[a0].copy()
            if a1 >= 0:
                x &= atom_bits[a1]
            if a2 >= 0:
                x &= atom_bits[a2]
            for m in range(mask_bits.shape[0]):
                out[ci, m] = int(np.bitwise_count(x & mask_bits[m]).sum())
        return out


def _combos(n_atoms: int, names: list[str], max_size: int = 3) -> np.ndarray:
    group_of = {}
    for gi, g in enumerate(EXCLUSIVE_GROUPS):
        for a in g:
            group_of[a] = gi
    out = []
    for size in range(1, max_size + 1):
        for combo in itertools.combinations(range(n_atoms), size):
            gs = [group_of.get(names[i], -1 - i) for i in combo]
            if len(set(gs)) < len(gs):
                continue  # two atoms from the same mutually exclusive group
            out.append(list(combo) + [-1] * (3 - size))
    return np.array(out, dtype=np.int64)


# ------------------------------------------------------------------ statistics

def wilson_lower(wins: np.ndarray, n: np.ndarray, z: float = 1.96) -> np.ndarray:
    n = np.maximum(n, 1)
    p = wins / n
    denom = 1 + z * z / n
    centre = p + z * z / (2 * n)
    margin = z * np.sqrt(p * (1 - p) / n + z * z / (4 * n * n))
    return (centre - margin) / denom


def _binom_p_greater(k: int, n: int, p0: float) -> float:
    """P(X >= k) for X ~ Binomial(n, p0)."""
    try:
        from scipy.stats import binom
        return float(binom.sf(k - 1, n, p0))
    except ImportError:  # normal approximation
        if n == 0:
            return 1.0
        z = (k - 0.5 - n * p0) / math.sqrt(max(n * p0 * (1 - p0), 1e-9))
        return 0.5 * math.erfc(z / math.sqrt(2))


MIN_VAL_DAYS = 20  # distinct days in the unseen period a rule needs before it can be judged


def _day_level_p(per_day: np.ndarray, base: float) -> float:
    """One-sided test that the average per-day success rate beats the base rate, treating each
    distinct day (not each symbol-day) as one observation."""
    x = np.asarray(per_day, dtype=float)
    n = len(x)
    if n < 3:
        return 1.0
    sd = x.std(ddof=1)
    if sd == 0:
        return 0.0 if x.mean() > base else 1.0
    t = (x.mean() - base) / (sd / math.sqrt(n))
    try:
        from scipy.stats import t as tdist
        return float(tdist.sf(t, n - 1))
    except ImportError:
        return 0.5 * math.erfc(t / math.sqrt(2))


def describe(names: list[str]) -> str:
    return " AND ".join(ATOMS[n] for n in names)


# ------------------------------------------------------------------ mining

def mine(ds: Dataset, min_disc: int, min_val: int, min_lift: float = 0.08) -> list[dict]:
    names = list(ATOMS)
    n_atoms = len(names)
    oc_idx = {i for i, n in enumerate(names) if n in OC_ATOMS}

    # discovery / validation splits by date (overall, and within the option-chain window)
    d_all = np.sort(ds.dates)
    cut = d_all[int(len(d_all) * DISC_FRACTION)]
    disc, val = ds.dates < cut, ds.dates >= cut
    oc_dates = np.sort(ds.dates[ds.oc_defined])
    if len(oc_dates) > 200:
        oc_cut = oc_dates[int(len(oc_dates) * OC_DISC_FRACTION)]
        disc_oc, val_oc = ds.oc_defined & (ds.dates < oc_cut), ds.oc_defined & (ds.dates >= oc_cut)
    else:
        oc_cut = None
        disc_oc = val_oc = np.zeros(len(ds.dates), dtype=bool)

    _, date_code = np.unique(ds.dates, return_inverse=True)
    n_days = int(date_code.max()) + 1
    keys = [(p, d) for p in PROFILES for d in (1, -1)]
    masks, mask_index = [], {}
    for split_name, (dm, vm) in {"std": (disc, val), "oc": (disc_oc, val_oc)}.items():
        for k in keys:
            valid, hit, _ = ds.outcomes[k]
            for part, pm in (("disc", dm), ("val", vm)):
                mask_index[(split_name, k, part, "n")] = len(masks)
                masks.append(_pack(valid & pm))
                mask_index[(split_name, k, part, "w")] = len(masks)
                masks.append(_pack(valid & pm & hit))
    mask_bits = np.vstack(masks)
    atom_bits = np.vstack([_pack(ds.atoms[:, i]) for i in range(n_atoms)])

    combos = _combos(n_atoms, names)
    t = time.time()
    counts = _count_combos(atom_bits, combos, mask_bits)
    log.info("%s: counted %d rules x %d masks in %.1fs", ds.group, len(combos), len(masks), time.time() - t)
    uses_oc = np.array([any(a in oc_idx for a in c if a >= 0) for c in combos])

    results = []
    for k in keys:
        pname, d = k
        valid, hit, rr = ds.outcomes[k]
        for split_name, sel in (("std", ~uses_oc), ("oc", uses_oc)):
            if split_name == "oc" and oc_cut is None:
                continue
            nd = counts[:, mask_index[(split_name, k, "disc", "n")]]
            wd = counts[:, mask_index[(split_name, k, "disc", "w")]]
            dm = disc if split_name == "std" else disc_oc
            vm = val if split_name == "std" else val_oc
            base_d = (valid & dm & hit).sum() / max(1, (valid & dm).sum())
            base_v = (valid & vm & hit).sum() / max(1, (valid & vm).sum())
            md = min_disc if split_name == "std" else max(15, min_disc // 3)
            ok = sel & (nd >= md) & (wd / np.maximum(nd, 1) >= base_d + min_lift)
            if not ok.any():
                continue
            score = np.where(ok, wilson_lower(wd, nd), -1)
            pre = np.argsort(-score)[:PRESCREEN]
            pre = pre[score[pre] > 0]
            # Re-rank by DAY-level performance in the discovery period: a rule that fires on all stocks on
            # the same few days is a few market bets, not hundreds of trades.
            min_days = MIN_DISC_DAYS[ds.group] if split_name == "std" else max(12, MIN_DISC_DAYS[ds.group] // 3)
            day_scores = []
            for ci in pre:
                m = valid & dm
                for a in combos[ci]:
                    if a >= 0:
                        m = m & ds.atoms[:, a]
                cnt = np.bincount(date_code[m], minlength=n_days)
                win = np.bincount(date_code[m], weights=hit[m].astype(float), minlength=n_days)
                days = cnt > 0
                per_day = win[days] / cnt[days]
                nd_days = len(per_day)
                if nd_days < min_days or per_day.mean() < base_d + min_lift:
                    continue
                lb = per_day.mean() - 1.645 * per_day.std(ddof=1) / math.sqrt(nd_days)
                day_scores.append((lb, ci))
            day_scores.sort(reverse=True)
            top = [ci for _, ci in day_scores[:SHORTLIST]]
            for ci in top:
                results.append(_evaluate(ds, combos[ci], names, k, split_name, dm, vm, base_d, base_v,
                                         int(nd[ci]), int(wd[ci]), min_val))
    # Benjamini-Hochberg false-discovery-rate control over everything shortlisted and testable:
    # among rules called "validated", the expected share of flukes is at most FDR.
    testable = sorted((r for r in results if r["p_value"] is not None), key=lambda r: r["p_value"])
    m = max(1, len(testable))
    running = 1.0
    for rank in range(len(testable), 0, -1):
        r = testable[rank - 1]
        running = min(running, r["p_value"] * m / rank)
        r["p_adjusted"] = running
    for r in results:
        r.setdefault("p_adjusted", None)
        v = r["validation"]
        beats = v["win_rate"] is not None and v["win_rate"] >= r["base_val"] + 0.05             and (v["day_win_rate"] or 0) >= r["base_val"] + 0.05
        consistent = v.get("years_beating_base") is None or v["years"] < 2 or v["years_beating_base"] >= 0.6
        if v["n"] < min_val or r["p_value"] is None:
            r["status"] = "insufficient data"
        elif r["p_adjusted"] < FDR and beats and consistent:
            r["status"] = "validated"
        elif beats:
            r["status"] = "promising"
        else:
            r["status"] = "rejected"
    results.sort(key=lambda r: (["validated", "promising", "insufficient data", "rejected"].index(r["status"]),
                                -(r["validation"]["win_rate"] or 0)))
    return results


def _evaluate(ds, combo, names, key, split_name, dm, vm, base_d, base_v, nd, wd, min_val) -> dict:
    pname, d = key
    valid, hit, rr = ds.outcomes[key]
    atom_ids = [a for a in combo if a >= 0]
    rule = np.ones(len(ds.dates), dtype=bool)
    for a in atom_ids:
        rule &= ds.atoms[:, a]
    rule &= valid

    def stats(mask):
        m = rule & mask
        n = int(m.sum())
        if n == 0:
            return {"n": 0, "wins": 0, "win_rate": None, "avg_r": None, "symbols": 0, "days": 0,
                    "day_win_rate": None}
        dates = ds.dates[m]
        # Per-day average outcome: when a rule fires for many symbols on the same day those trades are
        # one market bet, not independent ones, so "days" is the honest sample size.
        day_frame = pd.DataFrame({"d": dates, "w": hit[m].astype(float)}).groupby("d")["w"].mean()
        return {"n": n, "wins": int(hit[m].sum()), "win_rate": round(float(hit[m].mean()), 4),
                "avg_r": round(float(rr[m].mean()), 4), "symbols": int(len(set(ds.symbols[m]))),
                "days": int(len(day_frame)), "day_win_rate": round(float(day_frame.mean()), 4),
                "_per_day": day_frame.to_numpy()}

    disc_s, val_s = stats(dm), stats(vm)
    # Year-by-year consistency in the unseen period: share of years (with >= 5 trades) beating the base rate.
    vmask = rule & vm
    if vmask.any():
        vy = pd.Series(hit[vmask].astype(float), index=pd.DatetimeIndex(ds.dates[vmask].astype("datetime64[ns]")).year)
        g = vy.groupby(level=0).agg(["mean", "size"])
        g = g[g["size"] >= 5]
        val_s["years"] = int(len(g))
        val_s["years_beating_base"] = round(float((g["mean"] >= base_v).mean()), 3) if len(g) else None
    else:
        val_s["years"], val_s["years_beating_base"] = 0, None
    per_day = val_s.pop("_per_day", None)
    disc_s.pop("_per_day", None)
    p = _day_level_p(per_day, base_v) if val_s["days"] >= MIN_VAL_DAYS else None
    years = pd.DatetimeIndex(ds.dates[rule].astype("datetime64[ns]")).year
    by_year = {}
    for y in sorted(set(years)):
        sel = years == y
        by_year[int(y)] = {"n": int(sel.sum()), "win_rate": round(float(hit[rule][sel].mean()), 3)}
    recent_idx = np.argsort(ds.dates[rule])[-8:][::-1]
    recent = [{"symbol": str(ds.symbols[rule][i]), "date": str(ds.dates[rule][i])} for i in recent_idx]
    firing_now = sorted(s for s, (_, vec) in ds.latest.items() if all(vec[a] for a in atom_ids))
    rule_names = [names[a] for a in atom_ids]
    return {
        "id": f"{ds.group}|{pname}|{'L' if d == 1 else 'S'}|{'+'.join(rule_names)}",
        "group": ds.group, "profile": pname, "profile_label": PROFILES[pname]["label"],
        "direction": d, "side": "Bullish (buy CE)" if d == 1 else "Bearish (buy PE)",
        "atoms": rule_names, "description": describe(rule_names),
        "uses_option_chain": split_name == "oc",
        "discovery": disc_s, "validation": val_s,
        "base_disc": round(float(base_d), 4), "base_val": round(float(base_v), 4),
        "p_value": p, "by_year": by_year, "recent": recent, "firing_now": firing_now,
    }


# ------------------------------------------------------------------ run + persist

def run(source: str = "yahoo", groups: tuple[str, ...] = ("indices", "fno_stocks")) -> dict:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    out = {"generated_at": pd.Timestamp.now(tz="Asia/Kolkata").isoformat(), "source": source, "groups": {}}
    all_rules = []
    for g in groups:
        t = time.time()
        ds = build_dataset(g, source)
        min_disc, min_val = (40, 20) if g == "indices" else (150, 60)
        rules = mine(ds, min_disc, min_val)
        d_sorted = np.sort(ds.dates)
        out["groups"][g] = {
            "rows": int(len(ds.dates)), "symbols": int(len(set(ds.symbols))),
            "from": str(d_sorted[0]), "to": str(d_sorted[-1]),
            "split_date": str(d_sorted[int(len(d_sorted) * DISC_FRACTION)]),
            "rules_tested": int(len(_combos(len(ATOMS), list(ATOMS))) * len(PROFILES) * 2),
            "shortlisted": len(rules), "seconds": round(time.time() - t, 1),
        }
        all_rules.extend(rules)
    out["rules"] = all_rules
    (OUT_DIR / f"patterns_{source}.json").write_text(json.dumps(out, default=str))
    return out


def load(source: str = "yahoo") -> Optional[dict]:
    p = OUT_DIR / f"patterns_{source}.json"
    return json.loads(p.read_text()) if p.exists() else None


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    res = run()
    for g, info in res["groups"].items():
        print(g, info)
    by_status = pd.Series([r["status"] for r in res["rules"]]).value_counts().to_dict()
    print("status counts:", by_status)
