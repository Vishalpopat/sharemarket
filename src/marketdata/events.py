"""Event calendar: things that can blow up an option trade's assumptions.

- Company results / board meetings from NSE's public event calendar (upcoming, announced dates)
- NSE F&O trading holidays
- User events (RBI policy, Budget, election results, anything else) kept in data/events/user_events.json

`events_for(symbol, start, end)` returns the events that fall inside a trade's holding window.
"""
from __future__ import annotations

import json
import logging
import threading
import time
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Optional

import requests

log = logging.getLogger(__name__)
DIR = Path(__file__).resolve().parents[2] / "data" / "events"
NSE_EVENTS = DIR / "nse_events.json"
NSE_HOLIDAYS = DIR / "nse_holidays.json"
USER_EVENTS = DIR / "user_events.json"
MAX_AGE = 12 * 3600
_HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/120", "Accept": "application/json",
            "Referer": "https://www.nseindia.com/"}
_lock = threading.Lock()


def _fresh(p: Path) -> bool:
    return p.exists() and time.time() - p.stat().st_mtime < MAX_AGE


def _fetch_json(url: str, cache: Path):
    with _lock:
        if _fresh(cache):
            return json.loads(cache.read_text())
        try:
            r = requests.get(url, headers=_HEADERS, timeout=20)
            r.raise_for_status()
            data = r.json()
            DIR.mkdir(parents=True, exist_ok=True)
            cache.write_text(json.dumps(data))
            return data
        except Exception as e:
            log.info("could not refresh %s: %s", url, e)
            return json.loads(cache.read_text()) if cache.exists() else None


def _parse(d: str) -> Optional[date]:
    for fmt in ("%d-%b-%Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(d.strip(), fmt).date()
        except ValueError:
            continue
    return None


def company_events() -> list[dict]:
    raw = _fetch_json("https://www.nseindia.com/api/event-calendar", NSE_EVENTS) or []
    out = []
    for e in raw:
        d = _parse(str(e.get("date", "")))
        if not d:
            continue
        purpose = str(e.get("purpose", ""))
        out.append({"date": d.isoformat(), "symbol": str(e.get("symbol", "")).upper(), "label": purpose,
                    "kind": "results" if "result" in purpose.lower() else "corporate", "source": "NSE"})
    return out


def holidays() -> list[dict]:
    raw = _fetch_json("https://www.nseindia.com/api/holiday-master?type=trading", NSE_HOLIDAYS) or {}
    rows = raw.get("FO") or raw.get("CM") or []
    out = []
    for h in rows:
        d = _parse(str(h.get("tradingDate", "")))
        if d:
            out.append({"date": d.isoformat(), "symbol": None, "label": f"NSE holiday: {h.get('description', '')}",
                        "kind": "holiday", "source": "NSE"})
    return out


def user_events() -> list[dict]:
    if not USER_EVENTS.exists():
        return []
    try:
        return json.loads(USER_EVENTS.read_text())
    except ValueError:
        return []


def add_user_event(day: str, label: str, symbol: Optional[str] = None, kind: str = "macro") -> dict:
    d = _parse(day)
    if not d:
        raise ValueError("date must be YYYY-MM-DD or DD-Mon-YYYY")
    if not label.strip():
        raise ValueError("label is required")
    ev = {"id": f"u{int(time.time() * 1000)}", "date": d.isoformat(), "symbol": (symbol or "").upper() or None,
          "label": label.strip()[:120], "kind": kind, "source": "you"}
    items = user_events() + [ev]
    DIR.mkdir(parents=True, exist_ok=True)
    USER_EVENTS.write_text(json.dumps(sorted(items, key=lambda x: x["date"]), indent=1))
    return ev


def remove_user_event(event_id: str) -> None:
    items = [e for e in user_events() if e.get("id") != event_id]
    DIR.mkdir(parents=True, exist_ok=True)
    USER_EVENTS.write_text(json.dumps(items, indent=1))


def all_events() -> list[dict]:
    return sorted(company_events() + holidays() + user_events(), key=lambda e: e["date"])


def events_for(symbol: str, start: date, end: date, events: Optional[list[dict]] = None) -> list[dict]:
    """Events inside [start, end] that apply to this symbol: its own company events plus market-wide ones."""
    sym = symbol.upper()
    out = []
    for e in events if events is not None else all_events():
        d = date.fromisoformat(e["date"])
        if start <= d <= end and (e.get("symbol") in (None, "", sym)):
            out.append(e)
    return out


def holding_window(entry: date, sessions: int) -> date:
    """Approximate end date of a holding period of `sessions` trading days (weekdays, skipping known holidays)."""
    hol = {e["date"] for e in holidays()}
    d, n = entry, 0
    while n < sessions:
        d += timedelta(days=1)
        if d.weekday() < 5 and d.isoformat() not in hol:
            n += 1
    return d
