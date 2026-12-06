"""Portfolio-level risk limits applied to suggestions, using the open (paper) positions.

Checked in suggestion rank order, so when several stocks from one sector signal together only the best
ones pass the sector cap (same-day, same-sector trades are largely one bet, not several).
"""
from __future__ import annotations

from datetime import date, datetime
from typing import Optional

DEFAULT_LIMITS = {
    "max_open_positions": 5,
    "max_total_risk_pct": 0.05,      # sum of open trades' planned losses, as a fraction of capital
    "max_per_sector": 2,
    "max_new_per_day": 3,
    "daily_loss_limit_pct": 0.03,    # stop suggesting new trades after losing this much today
}


def sector_of(symbol: str) -> str:
    from .marketdata import universe
    if symbol in universe.INDICES:
        return "Index"
    try:
        from .marketdata.categories import nifty500
        m = dict(zip(nifty500()["symbol"], nifty500()["industry"]))
        return m.get(symbol, "Other")
    except Exception:
        return "Other"


def trade_risk(t: dict) -> float:
    """Planned loss of an open paper trade, in rupees."""
    if t["instrument"] == "OPTION":
        if t.get("prem_stop") is not None:
            return max(0.0, (t["entry_price"] - t["prem_stop"]) * t["qty"])
        return t["entry_price"] * t["qty"]
    if t.get("entry_underlying") and t.get("stop") is not None:
        return abs(t["entry_underlying"] - t["stop"]) * t["qty"]
    return 0.0


def portfolio_state(marked_trades: list[dict], capital: float, today: Optional[date] = None,
                    broker_positions: Optional[list[dict]] = None) -> dict:
    """Paper trades plus (optionally) real broker positions from src.broker_positions.as_risk_positions."""
    today = today or date.today()
    broker_positions = broker_positions or []
    open_ = [t for t in marked_trades if t["status"] == "open"]
    closed_today = [t for t in marked_trades if t["status"] == "closed" and t.get("exit_time")
                    and datetime.fromisoformat(t["exit_time"]).date() == today]
    opened_today = [t for t in marked_trades if datetime.fromisoformat(t["created_at"]).date() == today]
    open_risk = sum(trade_risk(t) for t in open_)
    pnl_today = sum(t.get("pnl") or 0 for t in closed_today) + sum(t.get("pnl") or 0 for t in open_)
    sectors: dict[str, int] = {}
    for sym in [t["symbol"] for t in open_] + [b["symbol"] for b in broker_positions]:
        sec = sector_of(sym)
        sectors[sec] = sectors.get(sec, 0) + 1
    open_risk += sum(b["risk"] or 0 for b in broker_positions)
    uncapped = [b["symbol"] for b in broker_positions if b["risk"] is None]
    return {
        "open_positions": len(open_) + len(broker_positions), "open_risk": round(open_risk, 2),
        "broker_positions": len(broker_positions), "broker_uncapped": uncapped,
        "open_risk_pct": round(open_risk / capital, 4) if capital else None,
        "new_today": len(opened_today), "pnl_today": round(pnl_today, 2),
        "pnl_today_pct": round(pnl_today / capital, 4) if capital else None,
        "sectors": sectors,
        "open_symbols": sorted({t["symbol"] for t in open_} | {b["symbol"] for b in broker_positions}),
    }


def apply_limits(suggestions: list[dict], state: dict, capital: float, limits: dict) -> list[dict]:
    """Annotate each suggestion with suggestion['risk'] = {allowed, reasons, sector, trade_risk}."""
    lim = {**DEFAULT_LIMITS, **{k: v for k, v in limits.items() if k in DEFAULT_LIMITS}}
    budget_left = lim["max_total_risk_pct"] * capital - state["open_risk"]
    slots_left = lim["max_open_positions"] - state["open_positions"]
    new_left = lim["max_new_per_day"] - state["new_today"]
    sector_used = dict(state["sectors"])
    loss_hit = state["pnl_today_pct"] is not None and state["pnl_today_pct"] <= -lim["daily_loss_limit_pct"]
    for s in suggestions:
        sym = s["signal"]["symbol"]
        sec = sector_of(sym)
        opt = s.get("option")
        risk = (opt or {}).get("max_loss") or 0.0
        reasons = []
        if loss_hit:
            reasons.append(f"daily loss limit reached ({state['pnl_today_pct']:.1%} today)")
        if opt is not None and opt.get("lots") == 0:
            reasons.append("one lot already exceeds your per-trade risk (raise risk % or skip)")
        if sym in state["open_symbols"]:
            reasons.append("already have an open position in this symbol")
        if slots_left <= 0:
            reasons.append(f"max open positions ({lim['max_open_positions']}) reached")
        if new_left <= 0:
            reasons.append(f"max new trades per day ({lim['max_new_per_day']}) reached")
        if risk and risk > budget_left:
            reasons.append(f"would exceed total risk budget ({lim['max_total_risk_pct']:.0%} of capital)")
        if sector_used.get(sec, 0) >= lim["max_per_sector"]:
            reasons.append(f"sector limit: already {sector_used.get(sec, 0)} in {sec}")
        allowed = not reasons
        if allowed:  # reserve capacity for the higher-ranked suggestion
            slots_left -= 1
            new_left -= 1
            budget_left -= risk
            sector_used[sec] = sector_used.get(sec, 0) + 1
        s["risk"] = {"allowed": allowed, "reasons": reasons, "sector": sec, "trade_risk": round(risk, 2)}
    return suggestions
