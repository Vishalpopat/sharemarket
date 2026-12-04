"""Stock categories (index membership, sector, F&O eligibility) from NSE's official files.

Sources (public CSVs, cached in data/universe and refreshed weekly; the cached copy is used if a refresh fails):
- Index constituents from niftyindices.com (ind_*.csv) - also carry each stock's industry
- F&O underlyings and lot sizes from nsearchives.nseindia.com/content/fo/fo_mktlots.csv
"""
from __future__ import annotations

import io
import logging
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

import pandas as pd
import requests

log = logging.getLogger(__name__)
DIR = Path(__file__).resolve().parents[2] / "data" / "universe"
MAX_AGE = 7 * 86400
_HEADERS = {"User-Agent": "Mozilla/5.0"}
_INDEX_URL = "https://www.niftyindices.com/IndexConstituent/{}.csv"
_FO_URL = "https://nsearchives.nseindia.com/content/fo/fo_mktlots.csv"
_lock = threading.Lock()


@dataclass(frozen=True)
class Category:
    key: str
    label: str
    group: str          # "Index" | "Banks" | "Sector" | "Derivatives"
    source: str         # index file name, "industry:<name>", or "fno"


# Fixed categories. Sector categories are added dynamically from Nifty 500 industries.
FIXED = [
    Category("FNO", "F&O stocks (all)", "Derivatives", "fno"),
    Category("NIFTY50", "Nifty 50", "Index", "ind_nifty50list"),
    Category("NIFTYNEXT50", "Nifty Next 50", "Index", "ind_niftynext50list"),
    Category("MIDCAP150", "Nifty Midcap 150", "Index", "ind_niftymidcap150list"),
    Category("SMALLCAP250", "Nifty Smallcap 250", "Index", "ind_niftysmallcap250list"),
    Category("NIFTY500", "Nifty 500", "Index", "ind_nifty500list"),
    Category("BANKS", "Banks (all)", "Banks", "banks"),
    Category("PVTBANK", "Private banks", "Banks", "ind_nifty_privatebanklist"),
    Category("PSUBANK", "PSU banks", "Banks", "ind_niftypsubanklist"),
]

# Friendlier names for Nifty 500 industry labels.
SECTOR_LABELS = {
    "Financial Services": "BFSI (banks, NBFC, insurance)",
    "Healthcare": "Healthcare & pharma",
    "Information Technology": "IT",
    "Automobile and Auto Components": "Auto",
    "Fast Moving Consumer Goods": "FMCG",
    "Metals & Mining": "Metals & mining",
    "Oil Gas & Consumable Fuels": "Oil & gas",
}


def _sector_key(industry: str) -> str:
    return "SECTOR:" + "".join(ch for ch in industry.upper() if ch.isalnum())


def _fetch(url: str, path: Path) -> Optional[bytes]:
    try:
        r = requests.get(url, headers=_HEADERS, timeout=20)
        r.raise_for_status()
        if len(r.content) < 50:
            raise ValueError("empty file")
        path.write_bytes(r.content)
        return r.content
    except Exception as e:
        log.warning("could not refresh %s: %s", url, e)
        return path.read_bytes() if path.exists() else None


def _load(name: str, url: str) -> Optional[bytes]:
    DIR.mkdir(parents=True, exist_ok=True)
    path = DIR / f"{name}.csv"
    with _lock:
        if path.exists() and time.time() - path.stat().st_mtime < MAX_AGE:
            return path.read_bytes()
        return _fetch(url, path)


def index_members(file: str) -> pd.DataFrame:
    """Columns: symbol, company, industry."""
    raw = _load(file, _INDEX_URL.format(file))
    if raw is None:
        return pd.DataFrame(columns=["symbol", "company", "industry"])
    df = pd.read_csv(io.BytesIO(raw))
    df.columns = [c.strip().lower() for c in df.columns]
    return pd.DataFrame({
        "symbol": df["symbol"].astype(str).str.strip().str.upper(),
        "company": df.get("company name", df["symbol"]).astype(str).str.strip(),
        "industry": df.get("industry", "").astype(str).str.strip(),
    })


def fno_lots() -> dict[str, int]:
    """F&O underlying -> lot size for the nearest contract month (indices and stocks)."""
    raw = _load("fo_mktlots", _FO_URL)
    if raw is None:
        return {}
    df = pd.read_csv(io.BytesIO(raw), header=None, dtype=str).fillna("")
    out = {}
    for _, row in df.iterrows():
        sym = row[1].strip().upper()
        if not sym or sym == "SYMBOL":
            continue
        for v in row[2:]:
            v = v.strip()
            if v.isdigit():
                out[sym] = int(v)
                break
    return out


INDEX_UNDERLYINGS = {"NIFTY", "BANKNIFTY", "FINNIFTY", "MIDCPNIFTY", "NIFTYNXT50", "NIFTYFPI"}


def fno_stocks() -> set[str]:
    return {s for s in fno_lots() if s not in INDEX_UNDERLYINGS}


def nifty500() -> pd.DataFrame:
    return index_members("ind_nifty500list")


def all_categories() -> list[Category]:
    cats = list(FIXED)
    industries = sorted(i for i in nifty500()["industry"].unique() if i and i.lower() != "industry")
    for ind in industries:
        cats.append(Category(_sector_key(ind), SECTOR_LABELS.get(ind, ind), "Sector", f"industry:{ind}"))
    return cats


def members(cat: Category) -> set[str]:
    if cat.source == "fno":
        return fno_stocks()
    if cat.source == "banks":
        out: set[str] = set()
        for f in ("ind_niftybanklist", "ind_nifty_privatebanklist", "ind_niftypsubanklist"):
            out |= set(index_members(f)["symbol"])
        return out
    if cat.source.startswith("industry:"):
        n5 = nifty500()
        return set(n5.loc[n5["industry"] == cat.source.split(":", 1)[1], "symbol"])
    return set(index_members(cat.source)["symbol"])


def resolve_stocks(keys: list[str], mode: str = "any", fno_only: bool = True) -> list[str]:
    """Stocks in any/all of the selected categories, optionally limited to F&O stocks."""
    cats = {c.key: c for c in all_categories()}
    sets = [members(cats[k]) for k in keys if k in cats]
    if not sets:
        return []
    chosen = set.intersection(*sets) if mode == "all" else set.union(*sets)
    if fno_only:
        chosen &= fno_stocks()
    return sorted(chosen)


def catalog() -> list[dict]:
    fno = fno_stocks()
    out = []
    for c in all_categories():
        m = members(c)
        out.append({"key": c.key, "label": c.label, "group": c.group, "count": len(m), "fno_count": len(m & fno)})
    return out


# ------------------------------------------------------------------ symbol search

_EQUITY_URL = "https://nsearchives.nseindia.com/content/equities/EQUITY_L.csv"


def equity_list() -> pd.DataFrame:
    """All NSE-listed equities: symbol, company."""
    raw = _load("equity_list", _EQUITY_URL)
    if raw is None:
        n5 = nifty500()
        return n5[["symbol", "company"]]
    df = pd.read_csv(io.BytesIO(raw))
    df.columns = [c.strip().lower() for c in df.columns]
    return pd.DataFrame({
        "symbol": df["symbol"].astype(str).str.strip().str.upper(),
        "company": df["name of company"].astype(str).str.replace(r"\s+", " ", regex=True).str.strip(),
    })


_search_cache: dict = {"at": 0.0, "rows": None}


def _search_rows() -> list[dict]:
    if _search_cache["rows"] is None or time.time() - _search_cache["at"] > 3600:
        lots = fno_lots()
        rows = [{"symbol": s, "company": name, "fno": s in lots, "lot_size": lots.get(s), "kind": "EQ"}
                for s, name in equity_list()[["symbol", "company"]].itertuples(index=False)]
        from .universe import INDICES
        rows += [{"symbol": s, "company": "Index", "fno": s in lots or s == "SENSEX", "lot_size": u.lot_size, "kind": "INDEX"}
                 for s, u in INDICES.items()]
        _search_cache.update(at=time.time(), rows=rows)
    return _search_cache["rows"]


def search(q: str, limit: int = 12, fno_only: bool = False) -> list[dict]:
    """Rank: exact symbol, symbol prefix, company word prefix, symbol contains, company contains.
    F&O names come first within each tier."""
    q = q.strip().upper()
    if not q:
        return []
    scored = []
    for r in _search_rows():
        if fno_only and not r["fno"]:
            continue
        sym, comp = r["symbol"], r["company"].upper()
        if sym == q:
            tier = 0
        elif sym.startswith(q):
            tier = 1
        elif any(w.startswith(q) for w in comp.replace("-", " ").split()):
            tier = 2
        elif q in sym:
            tier = 3
        elif q in comp:
            tier = 4
        else:
            continue
        scored.append((tier, not r["fno"], len(sym), sym, r))
    scored.sort(key=lambda x: x[:4])
    return [x[4] for x in scored[:limit]]
