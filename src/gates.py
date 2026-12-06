"""Checks applied to every suggestion before it is shown: market regime, India VIX, upcoming events.

Each check returns {"type", "level", "message"} where level is "block" (the app recommends skipping),
"warn" (trade only knowingly) or "info" (favourable context).
"""
from __future__ import annotations

from datetime import date
from typing import Optional

from .backtest import Trade

MIN_REGIME_TRADES = 40


def regime_gate(strategy: str, regime: str, pool: list[Trade]) -> Optional[dict]:
    """Data-driven: how this strategy has done (all symbols) in the same trend x volatility regime."""
    same = [t for t in pool if t.strategy == strategy and t.regime == regime]
    if len(same) < MIN_REGIME_TRADES:
        return None
    avg_r = sum(t.r for t in same) / len(same)
    win = sum(t.r > 0 for t in same) / len(same)
    label = regime.replace("|", " / ")
    if avg_r < -0.03:
        return {"type": "regime", "level": "block",
                "message": f"This strategy loses in the current regime ({label}): {len(same)} past trades, "
                           f"{win:.0%} win, {avg_r:+.2f}R average"}
    if avg_r > 0.10:
        return {"type": "regime", "level": "info",
                "message": f"Favourable regime ({label}): {len(same)} past trades, {win:.0%} win, {avg_r:+.2f}R average"}
    return None


def vix_gate(vix_now: Optional[float], max_vix: Optional[float]) -> Optional[dict]:
    if vix_now is None or not max_vix:
        return None
    if vix_now > max_vix:
        return {"type": "vix", "level": "block",
                "message": f"India VIX {vix_now:.1f} is above your limit of {max_vix:.0f} for buying options "
                           "(premiums are expensive and moves erratic)"}
    return None


def event_gates(symbol: str, entry: date, hold_sessions: int, option_expiry: Optional[str]) -> list[dict]:
    from .marketdata import events
    end = events.holding_window(entry, hold_sessions)
    if option_expiry:
        end = min(end, date.fromisoformat(option_expiry))
    out = []
    for e in events.events_for(symbol, entry, end):
        if e["kind"] == "results":
            out.append({"type": "event", "level": "warn",
                        "message": f"{symbol} {e['label'].lower()} on {e['date']}: implied volatility usually collapses "
                                   "after results (IV crush). Exit before, or use a spread"})
        elif e["kind"] == "holiday":
            out.append({"type": "event", "level": "info", "message": f"{e['label']} on {e['date']} (one less session, "
                                                                      "theta still accrues)"})
        else:
            out.append({"type": "event", "level": "warn", "message": f"{e['label']} on {e['date']} inside the holding window"})
    return out
