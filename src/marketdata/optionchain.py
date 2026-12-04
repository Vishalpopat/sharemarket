"""End-of-day option-chain history from NSE's public F&O bhavcopy (one file per trading day).

Each daily file has every F&O contract: close/settlement price, open interest (OI), change in OI,
underlying price, expiry, strike. We summarise it per underlying into a compact daily table:

- pcr_oi / pcr_oi_near : put OI / call OI (all expiries / nearest expiry)
- ce_oi_chg, pe_oi_chg : change in total call / put OI
- max_pain             : nearest-expiry strike where option writers pay out least
- call_wall, put_wall  : nearest-expiry strikes with the largest call / put OI (resistance / support)
- atm_iv               : implied volatility of the ATM straddle, nearest expiry with >= 2 days left
- skew                 : IV of ~5% OTM put minus ~5% OTM call (fear premium)
- fut_close, fut_oi, fut_oi_chg, basis_pct : nearest futures contract

Only the summaries are stored (data/optionchain/summary.parquet), not the raw files.
The current file format exists from 8 Jul 2024; older days are skipped.
"""
from __future__ import annotations

import io
import logging
import threading
import time
import zipfile
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Callable, Optional

import numpy as np
import pandas as pd
import requests

from ..options import implied_vol

log = logging.getLogger(__name__)
DIR = Path(__file__).resolve().parents[2] / "data" / "optionchain"
SUMMARY = DIR / "summary.parquet"
MISSING = DIR / "no_file_dates.txt"      # holidays / weekends that have no bhavcopy
URL = "https://nsearchives.nseindia.com/content/fo/BhavCopy_NSE_FO_0_0_0_{d:%Y%m%d}_F_0000.csv.zip"
FIRST_DAY = date(2024, 7, 8)
_HEADERS = {"User-Agent": "Mozilla/5.0"}
_lock = threading.Lock()

# Index tickers in the bhavcopy -> engine symbols
TICKER_MAP = {"NIFTY": "NIFTY", "BANKNIFTY": "BANKNIFTY", "FINNIFTY": "FINNIFTY", "MIDCPNIFTY": "MIDCPNIFTY",
              "NIFTYNXT50": "NIFTYNXT50"}

progress: dict = {"running": False, "done": 0, "total": 0, "current": None, "error": None}


def _max_pain(strikes: np.ndarray, ce_oi: np.ndarray, pe_oi: np.ndarray) -> float:
    # Payout to option holders if expiry settles at each candidate strike.
    k = strikes[:, None]
    s = strikes[None, :]
    pay = (np.maximum(s - k, 0) * ce_oi[:, None]).sum(0) + (np.maximum(k - s, 0) * pe_oi[:, None]).sum(0)
    return float(strikes[int(np.argmin(pay))])


def _iv(price: float, spot: float, strike: float, years: float, cp: str) -> Optional[float]:
    if not (price and price > 0 and spot > 0 and years > 0):
        return None
    return implied_vol(price, spot, strike, years, cp)


def summarise(raw: pd.DataFrame, day: date) -> pd.DataFrame:
    """One row per underlying from a bhavcopy DataFrame."""
    df = raw.copy()
    df.columns = [c.strip() for c in df.columns]
    df["TckrSymb"] = df["TckrSymb"].astype(str).str.strip()
    df["XpryDt"] = pd.to_datetime(df["XpryDt"]).dt.date
    num = ["StrkPric", "ClsPric", "SttlmPric", "UndrlygPric", "OpnIntrst", "ChngInOpnIntrst", "TtlTradgVol", "NewBrdLotQty"]
    for c in num:
        df[c] = pd.to_numeric(df[c], errors="coerce")
    opts = df[df["FinInstrmTp"].isin(["IDO", "STO"]) & df["OptnTp"].isin(["CE", "PE"])]
    futs = df[df["FinInstrmTp"].isin(["IDF", "STF"])]

    rows = []
    for sym, g in opts.groupby("TckrSymb"):
        spot = float(g["UndrlygPric"].dropna().iloc[0]) if g["UndrlygPric"].notna().any() else np.nan
        ce, pe = g[g["OptnTp"] == "CE"], g[g["OptnTp"] == "PE"]
        expiries = sorted(e for e in g["XpryDt"].unique() if e >= day)
        if not expiries or not np.isfinite(spot):
            continue
        near = expiries[0]
        # For IV use an expiry with at least 2 days left (expiry-day IVs are meaningless).
        iv_exp = next((e for e in expiries if (e - day).days >= 2), near)
        gn = g[g["XpryDt"] == near]
        cen, pen = gn[gn["OptnTp"] == "CE"].set_index("StrkPric"), gn[gn["OptnTp"] == "PE"].set_index("StrkPric")
        strikes = np.array(sorted(set(cen.index) | set(pen.index)), dtype=float)
        ce_oi = cen["OpnIntrst"].reindex(strikes).fillna(0).to_numpy()
        pe_oi = pen["OpnIntrst"].reindex(strikes).fillna(0).to_numpy()

        gi = g[g["XpryDt"] == iv_exp]
        years = max(((datetime.combine(iv_exp, datetime.min.time()) + timedelta(hours=15, minutes=30))
                     - (datetime.combine(day, datetime.min.time()) + timedelta(hours=15, minutes=30))).total_seconds(), 0) / (365 * 86400)
        cei, pei = gi[gi["OptnTp"] == "CE"].set_index("StrkPric"), gi[gi["OptnTp"] == "PE"].set_index("StrkPric")
        common = sorted(set(cei.index) & set(pei.index))
        atm_iv = skew = None
        if common and years > 0:
            atm = min(common, key=lambda k: abs(k - spot))
            ivs = [_iv(float(cei.loc[atm, "SttlmPric"]), spot, atm, years, "CE"),
                   _iv(float(pei.loc[atm, "SttlmPric"]), spot, atm, years, "PE")]
            ivs = [v for v in ivs if v]
            atm_iv = float(np.mean(ivs)) if ivs else None
            put_k = min(pei.index, key=lambda k: abs(k - spot * 0.95))
            call_k = min(cei.index, key=lambda k: abs(k - spot * 1.05))
            piv = _iv(float(pei.loc[put_k, "SttlmPric"]), spot, put_k, years, "PE")
            civ = _iv(float(cei.loc[call_k, "SttlmPric"]), spot, call_k, years, "CE")
            skew = (piv - civ) if (piv and civ) else None

        f = futs[futs["TckrSymb"] == sym].sort_values("XpryDt")
        f = f[f["XpryDt"] >= day]
        fut = f.iloc[0] if len(f) else None
        ce_tot, pe_tot = ce["OpnIntrst"].sum(), pe["OpnIntrst"].sum()
        rows.append({
            "date": pd.Timestamp(day), "symbol": TICKER_MAP.get(sym, sym), "spot": spot, "near_expiry": pd.Timestamp(near),
            "ce_oi": float(ce_tot), "pe_oi": float(pe_tot),
            "pcr_oi": float(pe_tot / ce_tot) if ce_tot else np.nan,
            "pcr_oi_near": float(pe_oi.sum() / ce_oi.sum()) if ce_oi.sum() else np.nan,
            "ce_oi_chg": float(ce["ChngInOpnIntrst"].sum()), "pe_oi_chg": float(pe["ChngInOpnIntrst"].sum()),
            "max_pain": _max_pain(strikes, ce_oi, pe_oi) if len(strikes) else np.nan,
            "call_wall": float(strikes[int(np.argmax(ce_oi))]) if ce_oi.sum() else np.nan,
            "put_wall": float(strikes[int(np.argmax(pe_oi))]) if pe_oi.sum() else np.nan,
            "atm_iv": atm_iv, "skew": skew,
            "fut_close": float(fut["ClsPric"]) if fut is not None else np.nan,
            "fut_oi": float(fut["OpnIntrst"]) if fut is not None else np.nan,
            "fut_oi_chg": float(fut["ChngInOpnIntrst"]) if fut is not None else np.nan,
            "basis_pct": float((fut["ClsPric"] / spot - 1) * 100) if fut is not None and spot else np.nan,
            "lot_size": float(g["NewBrdLotQty"].dropna().iloc[0]) if g["NewBrdLotQty"].notna().any() else np.nan,
        })
    return pd.DataFrame(rows)


def fetch_day(day: date, session: Optional[requests.Session] = None) -> Optional[pd.DataFrame]:
    """Download and summarise one day. None when NSE has no file (holiday) for that date."""
    http = session or requests.Session()
    r = http.get(URL.format(d=day), headers=_HEADERS, timeout=40)
    if r.status_code == 404:
        return None
    r.raise_for_status()
    with zipfile.ZipFile(io.BytesIO(r.content)) as z:
        name = next(n for n in z.namelist() if n.endswith(".csv"))
        raw = pd.read_csv(z.open(name), low_memory=False)
    return summarise(raw, day)


def load_summary() -> pd.DataFrame:
    if not SUMMARY.exists():
        return pd.DataFrame()
    return pd.read_parquet(SUMMARY)


def _missing_dates() -> set[str]:
    return set(MISSING.read_text().split()) if MISSING.exists() else set()


def pending_dates(until: Optional[date] = None) -> list[date]:
    have = set(load_summary()["date"].dt.date) if SUMMARY.exists() else set()
    skip = _missing_dates()
    until = until or date.today()
    d, out = FIRST_DAY, []
    while d <= until:
        if d.weekday() < 5 and d not in have and d.isoformat() not in skip:
            out.append(d)
        d += timedelta(days=1)
    # The most recent weekday may simply not be published yet; it will be retried next time.
    return out


def update(until: Optional[date] = None, pause: float = 1.0, on_progress: Optional[Callable] = None) -> int:
    """Fetch every missing trading day up to `until`, politely (one file per `pause` seconds)."""
    if not _lock.acquire(blocking=False):
        return 0
    added = 0
    try:
        days = pending_dates(until)
        progress.update(running=True, done=0, total=len(days), error=None)
        DIR.mkdir(parents=True, exist_ok=True)
        http = requests.Session()
        batch: list[pd.DataFrame] = []
        today = date.today()
        for i, d in enumerate(days):
            progress.update(current=d.isoformat(), done=i)
            try:
                s = fetch_day(d, http)
            except Exception as e:
                log.warning("bhavcopy %s failed: %s", d, e)
                progress["error"] = f"{d}: {e}"
                time.sleep(pause * 3)
                continue
            if s is None:
                if (today - d).days > 3:  # don't permanently skip days that may be published late
                    with open(MISSING, "a") as fh:
                        fh.write(d.isoformat() + "\n")
            elif not s.empty:
                batch.append(s)
                added += 1
            if len(batch) >= 20 or (i == len(days) - 1 and batch):
                _append(batch)
                batch = []
            if on_progress:
                on_progress(i + 1, len(days))
            time.sleep(pause)
        if batch:
            _append(batch)
        progress.update(done=len(days))
    finally:
        progress["running"] = False
        _lock.release()
    return added


def _append(frames: list[pd.DataFrame]) -> None:
    old = load_summary()
    new = pd.concat([old, *frames], ignore_index=True) if len(old) else pd.concat(frames, ignore_index=True)
    new = new.drop_duplicates(["date", "symbol"], keep="last").sort_values(["symbol", "date"])
    new.to_parquet(SUMMARY, index=False)


def for_symbol(symbol: str) -> pd.DataFrame:
    """Daily option-chain summary for one underlying, indexed by date, with derived columns."""
    s = load_summary()
    if s.empty:
        return s
    d = s[s["symbol"] == symbol.upper()].sort_values("date").set_index("date")
    if d.empty:
        return d
    d["iv_rank"] = d["atm_iv"].rolling(252, min_periods=40).rank(pct=True)
    d["pcr_change_5d"] = d["pcr_oi"] - d["pcr_oi"].shift(5)
    d["fut_oi_chg_pct"] = d["fut_oi_chg"] / (d["fut_oi"] - d["fut_oi_chg"]).replace(0, np.nan) * 100
    return d
