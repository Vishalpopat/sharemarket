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
import os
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
from .fileio import read_parquet_retry, write_parquet_atomic

log = logging.getLogger(__name__)
DIR = Path(__file__).resolve().parents[2] / "data" / "optionchain"
SUMMARY = DIR / "summary.parquet"
MISSING = DIR / "no_file_dates.txt"      # holidays / weekends that have no bhavcopy
URL = "https://nsearchives.nseindia.com/content/fo/BhavCopy_NSE_FO_0_0_0_{d:%Y%m%d}_F_0000.csv.zip"
# Before 8 Jul 2024 NSE published the same data in an older layout at a different address.
OLD_URL = "https://nsearchives.nseindia.com/content/historical/DERIVATIVES/{y}/{mon}/fo{dd}{mon}{y}bhav.csv.zip"
NEW_FORMAT_FROM = date(2024, 7, 8)
FIRST_DAY = date(2011, 1, 3)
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
    futs = df[df["FinInstrmTp"].isin(["IDF", "STF"]) & (df["XpryDt"] >= day)].sort_values("XpryDt")
    # Group once; filtering the whole file per symbol is what made this slow.
    near_fut = {sym: g.iloc[0] for sym, g in futs.groupby("TckrSymb", sort=False)}

    # Plain numpy arrays, grouped by symbol once: pandas indexing inside the per-symbol loop was the bottleneck.
    opts = opts.sort_values(["TckrSymb", "XpryDt", "StrkPric"])
    sym_a = opts["TckrSymb"].to_numpy()
    exp_a = opts["XpryDt"].to_numpy()
    cp_a = opts["OptnTp"].to_numpy()
    k_a = opts["StrkPric"].to_numpy(dtype=float)
    oi_a = opts["OpnIntrst"].fillna(0).to_numpy(dtype=float)
    doi_a = opts["ChngInOpnIntrst"].fillna(0).to_numpy(dtype=float)
    stl_a = opts["SttlmPric"].to_numpy(dtype=float)
    und_a = opts["UndrlygPric"].to_numpy(dtype=float)
    lot_a = opts["NewBrdLotQty"].to_numpy(dtype=float)
    bounds = np.flatnonzero(np.r_[True, sym_a[1:] != sym_a[:-1], True])
    close_t = timedelta(hours=15, minutes=30)

    def side_map(mask: np.ndarray) -> dict[float, tuple[float, float]]:
        return {k: (oi, px) for k, oi, px in zip(k_a[mask], oi_a[mask], stl_a[mask])}

    rows = []
    for b0, b1 in zip(bounds[:-1], bounds[1:]):
        sl = slice(b0, b1)
        sym = sym_a[b0]
        und = und_a[sl]
        und = und[np.isfinite(und)]
        spot = float(und[0]) if len(und) else np.nan
        exps = exp_a[sl]
        cp = cp_a[sl]
        future_exps = sorted({e for e in exps if e >= day})
        if not future_exps or not np.isfinite(spot):
            continue
        near = future_exps[0]
        # For IV use an expiry with at least 2 days left (expiry-day IVs are meaningless).
        iv_exp = next((e for e in future_exps if (e - day).days >= 2), near)

        idx = np.arange(b0, b1)
        is_ce, is_pe = cp == "CE", cp == "PE"
        near_m = exps == near
        cen, pen = side_map(idx[near_m & is_ce]), side_map(idx[near_m & is_pe])
        strikes = np.array(sorted(set(cen) | set(pen)), dtype=float)
        ce_oi = np.array([cen.get(k, (0.0, 0.0))[0] for k in strikes])
        pe_oi = np.array([pen.get(k, (0.0, 0.0))[0] for k in strikes])

        iv_m = exps == iv_exp
        cei, pei = side_map(idx[iv_m & is_ce]), side_map(idx[iv_m & is_pe])
        years = max((datetime.combine(iv_exp, datetime.min.time()) + close_t
                     - (datetime.combine(day, datetime.min.time()) + close_t)).total_seconds(), 0) / (365 * 86400)
        common = sorted(set(cei) & set(pei))
        atm_iv = skew = None
        if common and years > 0:
            atm = min(common, key=lambda k: abs(k - spot))
            ivs = [v for v in (_iv(cei[atm][1], spot, atm, years, "CE"), _iv(pei[atm][1], spot, atm, years, "PE")) if v]
            atm_iv = float(np.mean(ivs)) if ivs else None
            put_k = min(pei, key=lambda k: abs(k - spot * 0.95))
            call_k = min(cei, key=lambda k: abs(k - spot * 1.05))
            piv = _iv(pei[put_k][1], spot, put_k, years, "PE")
            civ = _iv(cei[call_k][1], spot, call_k, years, "CE")
            skew = (piv - civ) if (piv and civ) else None

        fut = near_fut.get(sym)
        oi, doi = oi_a[sl], doi_a[sl]
        ce_tot, pe_tot = oi[is_ce].sum(), oi[is_pe].sum()
        lots = lot_a[sl]
        lots = lots[np.isfinite(lots)]
        rows.append({
            "date": pd.Timestamp(day), "symbol": TICKER_MAP.get(sym, sym), "spot": spot, "near_expiry": pd.Timestamp(near),
            "ce_oi": float(ce_tot), "pe_oi": float(pe_tot),
            "pcr_oi": float(pe_tot / ce_tot) if ce_tot else np.nan,
            "pcr_oi_near": float(pe_oi.sum() / ce_oi.sum()) if ce_oi.sum() else np.nan,
            "ce_oi_chg": float(doi[is_ce].sum()), "pe_oi_chg": float(doi[is_pe].sum()),
            "max_pain": _max_pain(strikes, ce_oi, pe_oi) if len(strikes) else np.nan,
            "call_wall": float(strikes[int(np.argmax(ce_oi))]) if ce_oi.sum() else np.nan,
            "put_wall": float(strikes[int(np.argmax(pe_oi))]) if pe_oi.sum() else np.nan,
            "atm_iv": atm_iv, "skew": skew,
            "fut_close": float(fut["ClsPric"]) if fut is not None else np.nan,
            "fut_oi": float(fut["OpnIntrst"]) if fut is not None else np.nan,
            "fut_oi_chg": float(fut["ChngInOpnIntrst"]) if fut is not None else np.nan,
            "basis_pct": float((fut["ClsPric"] / spot - 1) * 100) if fut is not None and spot else np.nan,
            "lot_size": float(lots[0]) if len(lots) else np.nan,
        })
    return pd.DataFrame(rows)


# Full strike-level chains are kept for these underlyings (for option-selling backtests on real
# settlement prices). Everything else keeps only the daily summary.
CHAIN_SYMBOLS = ("NIFTY", "BANKNIFTY", "FINNIFTY", "MIDCPNIFTY")
CHAIN_MAX_DAYS = 60
CHAINS = DIR / "chains"


def extract_chains(raw: pd.DataFrame, day: date) -> pd.DataFrame:
    """Strike-level rows for CHAIN_SYMBOLS, expiries within CHAIN_MAX_DAYS."""
    df = raw.copy()
    df.columns = [c.strip() for c in df.columns]
    df["TckrSymb"] = df["TckrSymb"].astype(str).str.strip()
    df = df[df["TckrSymb"].isin(CHAIN_SYMBOLS) & (df["FinInstrmTp"] == "IDO") & df["OptnTp"].isin(["CE", "PE"])]
    exp = pd.to_datetime(df["XpryDt"]).dt.date
    df = df[(exp >= day) & (exp <= day + timedelta(days=CHAIN_MAX_DAYS))]
    num = lambda c: pd.to_numeric(df[c], errors="coerce")
    return pd.DataFrame({
        "date": pd.Timestamp(day), "symbol": df["TckrSymb"].map(TICKER_MAP).fillna(df["TckrSymb"]),
        "expiry": pd.to_datetime(df["XpryDt"]), "strike": num("StrkPric"), "cp": df["OptnTp"],
        "settle": num("SttlmPric"), "close": num("ClsPric"), "high": num("HghPric"), "low": num("LwPric"),
        "oi": num("OpnIntrst"), "oi_chg": num("ChngInOpnIntrst"), "volume": num("TtlTradgVol"),
        "spot": num("UndrlygPric"), "lot": num("NewBrdLotQty"),
    }).reset_index(drop=True)


def _chain_path(day: date) -> Path:
    return CHAINS / f"{day.isoformat()}.parquet"


STOCK_CHAINS = DIR / "stock_chains"
STOCK_STRIKE_BAND = 0.15   # keep stock strikes within +/-15% of spot (wide enough to price exits after big moves)
STOCK_MAX_DAYS = 70


def extract_stock_chains(raw: pd.DataFrame, day: date) -> pd.DataFrame:
    """Strike-level rows for stock options near the money (for replaying stock setups on real premiums).
    Expects the current column layout (old files are converted first)."""
    df = raw.copy()
    df.columns = [c.strip() for c in df.columns]
    df = df[(df["FinInstrmTp"] == "STO") & df["OptnTp"].isin(["CE", "PE"])]
    exp = pd.to_datetime(df["XpryDt"]).dt.date
    df = df[(exp >= day) & (exp <= day + timedelta(days=STOCK_MAX_DAYS))]
    strike = pd.to_numeric(df["StrkPric"], errors="coerce")
    spot = pd.to_numeric(df["UndrlygPric"], errors="coerce")
    df = df[(strike - spot).abs() <= STOCK_STRIKE_BAND * spot]
    num = lambda c: pd.to_numeric(df[c], errors="coerce").astype("float32")
    return pd.DataFrame({
        "date": pd.Timestamp(day), "symbol": df["TckrSymb"].astype(str).str.strip(),
        "expiry": pd.to_datetime(df["XpryDt"]), "strike": num("StrkPric"), "cp": df["OptnTp"],
        "settle": num("SttlmPric"), "close": num("ClsPric"), "oi": num("OpnIntrst"),
        "volume": num("TtlTradgVol"), "spot": num("UndrlygPric"), "lot": num("NewBrdLotQty"),
    }).reset_index(drop=True)


def _stock_chain_path(day: date) -> Path:
    return STOCK_CHAINS / f"{day.isoformat()}.parquet"


def load_stock_chain(day: date) -> pd.DataFrame:
    p = _stock_chain_path(day)
    return read_parquet_retry(p) if p.exists() else pd.DataFrame()


_days_cache: dict = {}


def _dir_days(folder: Path) -> list[date]:
    """Dates of the per-day files in a folder, cached until the folder changes."""
    if not folder.exists():
        return []
    key = (str(folder), folder.stat().st_mtime)
    if key not in _days_cache:
        _days_cache[key] = sorted(date.fromisoformat(p.stem) for p in folder.glob("????-??-??.parquet"))
    return _days_cache[key]


def stock_chain_days() -> list[date]:
    return _dir_days(STOCK_CHAINS)


_spot_cache: dict = {}


def _spot_lookup() -> dict[str, pd.Series]:
    """Daily closes from the candle cache, used as the underlying price for old-format files
    (which have no underlying-price column). Loaded once per process."""
    if not _spot_cache:
        from .store import ROOT as CANDLES
        for f in (CANDLES / "yahoo").glob("*_1d.parquet"):
            try:
                c = pd.read_parquet(f)["close"]
                idx = pd.DatetimeIndex(c.index)
                c.index = (idx.tz_localize(None) if idx.tz is not None else idx).normalize()
                _spot_cache[f.name[:-len("_1d.parquet")].replace("_", "&")] = c
            except Exception:
                continue
    return _spot_cache


def convert_old_format(raw: pd.DataFrame, day: date) -> pd.DataFrame:
    """Map the pre-Jul-2024 bhavcopy layout onto the current one so the same summariser works."""
    df = raw.copy()
    df.columns = [c.strip() for c in df.columns]
    df = df[df["INSTRUMENT"].astype(str).str.strip().isin(["OPTIDX", "OPTSTK", "FUTIDX", "FUTSTK"])]
    kind = df["INSTRUMENT"].str.strip().map({"OPTIDX": "IDO", "OPTSTK": "STO", "FUTIDX": "IDF", "FUTSTK": "STF"})
    sym = df["SYMBOL"].astype(str).str.strip()
    out = pd.DataFrame({
        "TckrSymb": sym, "FinInstrmTp": kind,
        "XpryDt": pd.to_datetime(df["EXPIRY_DT"].astype(str).str.strip(), format="%d-%b-%Y").dt.strftime("%Y-%m-%d"),
        "StrkPric": df["STRIKE_PR"], "OptnTp": df["OPTION_TYP"].astype(str).str.strip().replace("XX", ""),
        "OpnPric": df["OPEN"], "HghPric": df["HIGH"], "LwPric": df["LOW"], "ClsPric": df["CLOSE"],
        "SttlmPric": df["SETTLE_PR"], "OpnIntrst": df["OPEN_INT"], "ChngInOpnIntrst": df["CHG_IN_OI"],
        "TtlTradgVol": df["CONTRACTS"], "NewBrdLotQty": np.nan,
    })
    # Underlying price. Indices: the cached index close (indices are never split-adjusted). Stocks: the
    # near-month futures close. Yahoo's stock history is adjusted for later splits/bonuses, so it is on
    # a different scale from that day's strikes; the future trades on the real scale.
    spots = _spot_lookup()
    ts = pd.Timestamp(day)
    und = {}
    for s_ in sym.unique():
        series = spots.get(s_)
        if s_ in TICKER_MAP and series is not None and ts in series.index:
            und[s_] = float(series.loc[ts])
    futs = out[out["FinInstrmTp"].isin(["IDF", "STF"])].sort_values("XpryDt").drop_duplicates("TckrSymb")
    for s_, px in zip(futs["TckrSymb"], futs["ClsPric"]):
        und.setdefault(s_, float(px))
    out["UndrlygPric"] = out["TckrSymb"].map(und)
    return out.reset_index(drop=True)


def fetch_day(day: date, session: Optional[requests.Session] = None) -> Optional[pd.DataFrame]:
    """Download one day: store its index chains and return its per-underlying summary.
    None when NSE has no file (holiday) for that date."""
    http = session or requests.Session()
    old = day < NEW_FORMAT_FROM
    url = OLD_URL.format(y=day.year, mon=day.strftime("%b").upper(), dd=day.strftime("%d")) if old else URL.format(d=day)
    r = http.get(url, headers=_HEADERS, timeout=40)
    if r.status_code == 404:
        return None
    r.raise_for_status()
    with zipfile.ZipFile(io.BytesIO(r.content)) as z:
        name = next(n for n in z.namelist() if n.endswith(".csv"))
        raw = pd.read_csv(z.open(name), low_memory=False)
    STOCK_CHAINS.mkdir(parents=True, exist_ok=True)
    if old:
        raw = convert_old_format(raw, day)
        write_parquet_atomic(extract_stock_chains(raw, day), _stock_chain_path(day), index=False)
        write_parquet_atomic(extract_chains(raw, day), _chain_path(day), index=False)
        summary = summarise(raw, day)
        # Stocks' underlying came from their future, so their basis is not measurable here.
        summary.loc[~summary["symbol"].isin(list(TICKER_MAP.values())), "basis_pct"] = np.nan
        return summary
    CHAINS.mkdir(parents=True, exist_ok=True)
    write_parquet_atomic(extract_chains(raw, day), _chain_path(day), index=False)
    write_parquet_atomic(extract_stock_chains(raw, day), _stock_chain_path(day), index=False)
    return summarise(raw, day)


def load_chain(day: date) -> pd.DataFrame:
    p = _chain_path(day)
    return read_parquet_retry(p) if p.exists() else pd.DataFrame()


def chain_days() -> list[date]:
    return _dir_days(CHAINS)


_summary_cache: dict = {"mtime": None, "df": None, "by_symbol": {}}
_summary_lock = threading.Lock()


def load_summary() -> pd.DataFrame:
    """The daily summary table, cached in memory and re-read only when the file changes."""
    if not SUMMARY.exists():
        return pd.DataFrame()
    mtime = SUMMARY.stat().st_mtime
    with _summary_lock:
        if _summary_cache["mtime"] != mtime:
            _summary_cache.update(mtime=mtime, df=read_parquet_retry(SUMMARY), by_symbol={})
        return _summary_cache["df"]


def _missing_dates() -> set[str]:
    return set(MISSING.read_text().split()) if MISSING.exists() else set()


def pending_dates(until: Optional[date] = None) -> list[date]:
    summarised = set(load_summary()["date"].dt.date) if SUMMARY.exists() else set()
    # a day is complete only with its summary, its index chains and its stock chains
    have = summarised & set(chain_days()) & set(stock_chain_days())
    skip = _missing_dates()
    until = until or date.today()
    d, out = FIRST_DAY, []
    while d <= until:
        if d.weekday() < 5 and d not in have and d.isoformat() not in skip:
            out.append(d)
        d += timedelta(days=1)
    # The most recent weekday may simply not be published yet; it will be retried next time.
    return out


LOCK_FILE = DIR / ".update.lock"
STALE_LOCK_SECONDS = 3 * 3600


def _acquire_file_lock() -> bool:
    """Cross-process lock, so the app and a manual `python -m ...` run never write the summary at once."""
    DIR.mkdir(parents=True, exist_ok=True)
    if LOCK_FILE.exists() and time.time() - LOCK_FILE.stat().st_mtime > STALE_LOCK_SECONDS:
        LOCK_FILE.unlink(missing_ok=True)  # left behind by a crashed run
    try:
        fd = os.open(LOCK_FILE, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError:
        return False
    os.write(fd, str(os.getpid()).encode())
    os.close(fd)
    return True


def update(until: Optional[date] = None, pause: float = 0.5, workers: int = 3,
           on_progress: Optional[Callable] = None) -> int:
    """Fetch every missing trading day up to `until`. `workers` downloads run in parallel, each waiting
    `pause` seconds between files; if NSE starts refusing or erroring, everyone backs off."""
    from concurrent.futures import ThreadPoolExecutor, as_completed
    if not _lock.acquire(blocking=False):
        return 0
    if not _acquire_file_lock():
        _lock.release()
        progress["error"] = "another update is already running"
        log.info("option-chain update already running in another process")
        return 0
    added = 0
    backoff = {"until": 0.0}
    try:
        days = pending_dates(until)
        progress.update(running=True, done=0, total=len(days), error=None)
        DIR.mkdir(parents=True, exist_ok=True)
        today = date.today()
        local = threading.local()

        def job(d: date):
            if not hasattr(local, "http"):
                local.http = requests.Session()
            for attempt in range(4):
                wait = backoff["until"] - time.time()
                if wait > 0:
                    time.sleep(wait)
                try:
                    res = fetch_day(d, local.http)
                    time.sleep(pause)
                    return d, res, None
                except Exception as e:  # rate limited / server error: back off everyone, then retry
                    backoff["until"] = time.time() + 10 * (attempt + 1)
                    err = e
            return d, None, err

        batch: list[pd.DataFrame] = []
        done = 0
        with ThreadPoolExecutor(max_workers=workers) as ex:
            futures = [ex.submit(job, d) for d in days]
            for fut in as_completed(futures):
                d, s_, err = fut.result()
                done += 1
                progress.update(current=d.isoformat(), done=done)
                if err is not None:
                    log.warning("bhavcopy %s failed: %s", d, err)
                    progress["error"] = f"{d}: {err}"
                elif s_ is None:
                    if (today - d).days > 3:  # don't permanently skip days that may be published late
                        with open(MISSING, "a") as fh:
                            fh.write(d.isoformat() + "\n")
                elif not s_.empty:
                    batch.append(s_)
                    added += 1
                if len(batch) >= 40:
                    _append(batch)
                    batch = []
                if on_progress:
                    on_progress(done, len(days))
        if batch:
            _append(batch)
        progress.update(done=len(days))
    finally:
        progress["running"] = False
        LOCK_FILE.unlink(missing_ok=True)
        _lock.release()
    return added


def _append(frames: list[pd.DataFrame]) -> None:
    old = load_summary()
    new = pd.concat([old, *frames], ignore_index=True) if len(old) else pd.concat(frames, ignore_index=True)
    new = new.drop_duplicates(["date", "symbol"], keep="last").sort_values(["symbol", "date"])
    write_parquet_atomic(new, SUMMARY, index=False)


def for_symbol(symbol: str) -> pd.DataFrame:
    """Daily option-chain summary for one underlying, indexed by date, with derived columns (cached)."""
    s = load_summary()
    key = symbol.upper()
    cached = _summary_cache["by_symbol"].get(key)
    if cached is not None:
        return cached
    result = _for_symbol_uncached(s, key)
    _summary_cache["by_symbol"][key] = result
    return result


def _for_symbol_uncached(s: pd.DataFrame, symbol: str) -> pd.DataFrame:
    if s.empty:
        return s
    d = s[s["symbol"] == symbol.upper()].sort_values("date").set_index("date")
    if d.empty:
        return d
    d["iv_rank"] = d["atm_iv"].rolling(252, min_periods=40).rank(pct=True)
    d["pcr_change_5d"] = d["pcr_oi"] - d["pcr_oi"].shift(5)
    d["fut_oi_chg_pct"] = d["fut_oi_chg"] / (d["fut_oi"] - d["fut_oi_chg"]).replace(0, np.nan) * 100
    return d


def coverage() -> dict:
    """What history is on disk, for the UI."""
    s = load_summary()
    pending = len(pending_dates())
    if s.empty:
        return {"days": 0, "first": None, "last": None, "symbols": 0, "pending_days": pending, **progress}
    d = s["date"].dt.date
    return {"days": int(d.nunique()), "first": d.min().isoformat(), "last": d.max().isoformat(),
            "symbols": int(s["symbol"].nunique()), "pending_days": pending, **progress}


if __name__ == "__main__":
    # Manual run: python -m src.marketdata.optionchain
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    todo = pending_dates()
    print(f"Option-chain history: {len(todo)} trading days to fetch (from {FIRST_DAY}).", flush=True)

    def show(done: int, total: int) -> None:
        if done % 10 == 0 or done == total:
            print(f"  {done}/{total} days", flush=True)

    added = update(on_progress=show)
    c = coverage()
    print(f"Added {added} days. On disk: {c['days']} days, {c['first']} .. {c['last']}, {c['symbols']} underlyings.")
