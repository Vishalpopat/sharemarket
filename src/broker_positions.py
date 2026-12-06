"""Read-only view of the real broker account (mStock Type B): open positions and holdings.

Used to show your actual trades next to paper trades, and to count them in the portfolio risk limits so a
suggestion is not made for a symbol you already hold. Nothing here can change the account: the client only
reaches allowlisted read-only endpoints (src/safety.py). Results are cached briefly so the signals page does
not call the broker on every refresh, and any failure simply means "not available".
"""
from __future__ import annotations

import logging
import threading
import time
from typing import Optional

log = logging.getLogger(__name__)
CACHE_SECONDS = 60
_lock = threading.Lock()
_cache: dict = {"at": 0.0, "data": None}


def _client(engine):
    b = engine.broker
    if hasattr(b, "positions") and hasattr(b, "holdings"):
        return b
    c = engine._live_chain_client()
    return c if c is not None and hasattr(c, "positions") else None


def fetch(engine, max_age: float = CACHE_SECONDS) -> dict:
    """{'available', 'positions', 'holdings', 'error', 'fetched_at'}; never raises."""
    with _lock:
        if _cache["data"] is not None and time.time() - _cache["at"] < max_age:
            return _cache["data"]
        c = _client(engine)
        if c is None:
            data = {"available": False, "positions": [], "holdings": [], "fetched_at": None,
                    "error": "No broker account connected (mStock Type B API key not set)"}
        else:
            try:
                data = {"available": True, "positions": c.positions(), "holdings": c.holdings(),
                        "fetched_at": time.strftime("%Y-%m-%dT%H:%M:%S"), "error": None}
            except Exception as e:
                log.info("broker positions unavailable: %s", e)
                data = {"available": False, "positions": [], "holdings": [], "fetched_at": None, "error": str(e)}
        _cache.update(at=time.time(), data=data)
        return data


def as_risk_positions(data: Optional[dict]) -> list[dict]:
    """Broker F&O positions in the shape risk.portfolio_state expects (symbol + money at risk)."""
    out = []
    for p in (data or {}).get("positions") or []:
        long_option = p.get("option_type") and p["qty"] > 0
        out.append({"symbol": p["symbol"], "qty": p["qty"],
                    # a long option can lose at most what was paid; shorts/futures have no fixed cap
                    "risk": round(p["avg_price"] * p["qty"], 2) if long_option else None,
                    "pnl": p.get("pnl")})
    return out
