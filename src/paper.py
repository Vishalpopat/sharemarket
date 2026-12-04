"""Paper (virtual) trades: take a suggestion without real money, track its value, exit when you choose.

Option positions are valued at the live option price when the broker provides a chain; otherwise at a
Black-Scholes model price from the current underlying, the IV recorded at entry, and the time left to
expiry. Stock positions are valued at the underlying price. Every row says which pricing was used.
"""
from __future__ import annotations

import json
import sqlite3
from datetime import date, datetime, time
from pathlib import Path
from typing import Optional

from .options import price as bs_price

DB = Path(__file__).resolve().parents[1] / "data" / "paper.db"
EXPIRY_CLOSE = time(15, 30)


class PaperBook:
    def __init__(self, path: Path = DB):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path = path
        with self._conn() as c:
            c.execute("""CREATE TABLE IF NOT EXISTS trades(
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                created_at TEXT, signal_id TEXT, symbol TEXT, strategy TEXT, style TEXT, direction INTEGER,
                instrument TEXT,            -- OPTION | STOCK
                option_type TEXT, strike REAL, expiry TEXT, iv REAL,
                lots INTEGER, lot_size INTEGER, qty INTEGER,
                entry_price REAL,           -- premium for options, share price for stock
                entry_underlying REAL,
                stop REAL, target1 REAL, target2 REAL,                 -- underlying levels
                prem_stop REAL, prem_t1 REAL, prem_t2 REAL,            -- premium levels (options)
                status TEXT DEFAULT 'open', exit_price REAL, exit_time TEXT, exit_reason TEXT,
                note TEXT, payload TEXT)""")
            # Trades opened before entries were snapped to the ₹0.05 tick (e.g. 2.91) showed phantom P&L
            # against tick-rounded marks. Snap open option entries once; already-valid prices are unchanged.
            c.execute("""UPDATE trades SET entry_price = ROUND(ROUND(entry_price / 0.05) * 0.05, 2)
                         WHERE status = 'open' AND instrument = 'OPTION'
                           AND ABS(entry_price - ROUND(entry_price / 0.05) * 0.05) > 1e-9""")

    def _conn(self):
        return sqlite3.connect(self.path)

    # ------------------------------------------------------------------ write
    def open_from_signal(self, row: dict, lots: Optional[int] = None, entry_price: Optional[float] = None,
                         qty: Optional[int] = None, note: str = "") -> int:
        s, o = row["signal"], row.get("option")
        if o:
            lot_size = int(o.get("lot_size") or 0) or 1
            n_lots = int(lots if lots is not None else (o.get("lots") or 1)) or 1
            values = dict(instrument="OPTION", option_type=o["option_type"], strike=o["strike"], expiry=o["expiry"],
                          iv=o["iv"], lots=n_lots, lot_size=lot_size, qty=n_lots * lot_size,
                          # Option premiums only trade in ₹0.05 steps; keep entry and marks on the same grid.
                          entry_price=to_tick(float(entry_price if entry_price is not None else o["premium_entry"])),
                          prem_stop=o["premium_stop"], prem_t1=o["premium_t1"], prem_t2=o["premium_t2"])
        else:
            q = int(qty or 1)
            values = dict(instrument="STOCK", option_type=None, strike=None, expiry=None, iv=None, lots=None,
                          lot_size=None, qty=q, entry_price=float(entry_price if entry_price is not None else row["spot"]),
                          prem_stop=None, prem_t1=None, prem_t2=None)
        if values["entry_price"] <= 0 or values["qty"] <= 0:
            raise ValueError("entry price and quantity must be positive")
        values.update(created_at=datetime.now().isoformat(timespec="seconds"), signal_id=row.get("id"),
                      symbol=s["symbol"], strategy=s["strategy"], style=s["style"], direction=s["direction"],
                      entry_underlying=row.get("spot"), stop=s["stop"], target1=s["target1"], target2=s["target2"],
                      note=note, payload=json.dumps(row))
        cols = ", ".join(values)
        with self._conn() as c:
            cur = c.execute(f"INSERT INTO trades({cols}) VALUES ({', '.join('?' for _ in values)})", list(values.values()))
            return int(cur.lastrowid)

    def close(self, trade_id: int, exit_price: float, reason: str = "manual") -> None:
        with self._conn() as c:
            n = c.execute("UPDATE trades SET status='closed', exit_price=?, exit_time=?, exit_reason=? "
                          "WHERE id=? AND status='open'",
                          (float(exit_price), datetime.now().isoformat(timespec="seconds"), reason, trade_id)).rowcount
        if not n:
            raise ValueError("trade not found or already closed")

    def delete(self, trade_id: int) -> None:
        with self._conn() as c:
            c.execute("DELETE FROM trades WHERE id=?", (trade_id,))

    # ------------------------------------------------------------------ read
    def rows(self) -> list[dict]:
        with self._conn() as c:
            c.row_factory = sqlite3.Row
            return [dict(r) for r in c.execute("SELECT * FROM trades ORDER BY id DESC").fetchall()]

    def get(self, trade_id: int) -> Optional[dict]:
        return next((r for r in self.rows() if r["id"] == trade_id), None)


TICK = 0.05  # NSE tick size for options and most equities


def to_tick(price: float, tick: float = TICK) -> float:
    return round(round(price / tick) * tick, 2)


def mark(t: dict, spot: Optional[float], now: datetime, chain_ltp: Optional[float] = None) -> dict:
    """Add current price, value and P&L to a trade row."""
    out = {k: v for k, v in t.items() if k != "payload"}
    qty = t["qty"]
    buy_value = t["entry_price"] * qty
    out["buy_value"] = round(buy_value, 2)
    out["spot"] = spot

    if t["status"] == "closed":
        cur, src = t["exit_price"], "exit"
    elif t["instrument"] == "OPTION":
        if chain_ltp is not None:
            cur, src = chain_ltp, "live"
        elif spot is not None:
            exp_dt = datetime.combine(date.fromisoformat(t["expiry"]), EXPIRY_CLOSE)
            years = max((exp_dt - now).total_seconds(), 0) / (365 * 86400)
            cur, src = bs_price(spot, t["strike"], years, t["iv"], t["option_type"]), "model"
        else:
            cur, src = None, "unavailable"
    else:
        cur, src = spot, "live"
    if cur is not None and src != "exit":
        # Quote marks on the exchange tick (₹0.05), the same grid the entry price is on; otherwise a
        # model price of 2.914 vs an entry of 2.91 shows phantom P&L on large quantities.
        cur = to_tick(cur)
    out["current_price"] = None if cur is None else round(cur, 2)
    out["price_source"] = src

    if cur is not None:
        # Options are always bought here (CE for bullish, PE for bearish), so P&L is long the premium.
        # Stock trades follow the signal direction.
        sign = 1 if t["instrument"] == "OPTION" else t["direction"]
        pnl = (cur - t["entry_price"]) * qty * sign
        out["current_value"] = round(cur * qty, 2)
        out["pnl"] = round(pnl, 2)
        out["pnl_pct"] = round(pnl / buy_value * 100, 2) if buy_value else None
    else:
        out["current_value"] = out["pnl"] = out["pnl_pct"] = None

    # Where the underlying stands relative to the plan.
    d = t["direction"]
    if spot is not None and t["status"] == "open":
        risk = abs(t["entry_underlying"] - t["stop"]) if t["entry_underlying"] else None
        out["r_now"] = round((spot - t["entry_underlying"]) * d / risk, 2) if risk else None
        if (spot - t["stop"]) * d <= 0:
            out["level_status"] = "SL hit"
        elif (spot - t["target2"]) * d >= 0:
            out["level_status"] = "T2 hit"
        elif (spot - t["target1"]) * d >= 0:
            out["level_status"] = "T1 hit"
        elif risk and abs(spot - t["stop"]) < 0.25 * risk:
            out["level_status"] = "Near SL"
        else:
            out["level_status"] = "In trade"
    else:
        out["r_now"] = None
        out["level_status"] = "Closed" if t["status"] == "closed" else "No price"

    opened = datetime.fromisoformat(t["created_at"])
    end = datetime.fromisoformat(t["exit_time"]) if t.get("exit_time") else now
    out["days_held"] = round((end - opened).total_seconds() / 86400, 1)
    if t["expiry"]:
        out["days_to_expiry"] = round((datetime.combine(date.fromisoformat(t["expiry"]), EXPIRY_CLOSE) - now).total_seconds() / 86400, 1)
        if out["days_to_expiry"] <= 0 and t["status"] == "open":
            out["level_status"] = "Expired"
    else:
        out["days_to_expiry"] = None
    return out


def summary(marked: list[dict]) -> dict:
    open_ = [t for t in marked if t["status"] == "open"]
    closed = [t for t in marked if t["status"] == "closed"]
    unreal = sum(t["pnl"] or 0 for t in open_)
    real = sum(t["pnl"] or 0 for t in closed)
    wins = [t for t in closed if (t["pnl"] or 0) > 0]
    return {
        "open_positions": len(open_),
        "invested": round(sum(t["buy_value"] for t in open_), 2),
        "current_value": round(sum(t["current_value"] or 0 for t in open_), 2),
        "unrealized_pnl": round(unreal, 2),
        "realized_pnl": round(real, 2),
        "total_pnl": round(unreal + real, 2),
        "closed_trades": len(closed),
        "win_rate": round(len(wins) / len(closed), 3) if closed else None,
        "avg_win": round(sum(t["pnl"] for t in wins) / len(wins), 2) if wins else None,
        "avg_loss": round(sum(t["pnl"] for t in closed if (t["pnl"] or 0) <= 0) / max(1, len(closed) - len(wins)), 2)
        if len(closed) > len(wins) else None,
    }
