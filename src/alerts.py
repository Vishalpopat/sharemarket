"""Alerts for new high-confidence suggestions and paper trades reaching their levels.

Every alert is stored once (deduplicated by key) in data/alerts.db; the dashboard shows them and raises
browser notifications. If TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID are set in .env, alerts are also sent
to that Telegram chat (the user's own bot; nothing is sent anywhere otherwise).
"""
from __future__ import annotations

import logging
import os
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Optional

import requests

log = logging.getLogger(__name__)
DB = Path(__file__).resolve().parents[1] / "data" / "alerts.db"
PAPER_LEVELS = {"SL hit": "warn", "T1 hit": "good", "T2 hit": "good", "Near SL": "warn", "Expired": "warn"}


def _conn():
    DB.parent.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(DB)
    c.execute("""CREATE TABLE IF NOT EXISTS alerts(id INTEGER PRIMARY KEY AUTOINCREMENT, key TEXT UNIQUE,
                 created_at TEXT, kind TEXT, level TEXT, title TEXT, body TEXT, link TEXT, sent_telegram INTEGER)""")
    return c


def _telegram_config() -> Optional[tuple[str, str]]:
    token, chat = os.getenv("TELEGRAM_BOT_TOKEN", ""), os.getenv("TELEGRAM_CHAT_ID", "")
    if not token or not chat or token.startswith("your_") or chat.startswith("your_"):
        return None
    return token, chat


def _send_telegram(text: str) -> bool:
    cfg = _telegram_config()
    if not cfg:
        return False
    try:
        r = requests.post(f"https://api.telegram.org/bot{cfg[0]}/sendMessage",
                          data={"chat_id": cfg[1], "text": text, "disable_web_page_preview": "true"}, timeout=10)
        return r.ok
    except Exception as e:
        log.info("telegram send failed: %s", e)
        return False


def raise_alert(key: str, kind: str, level: str, title: str, body: str, link: str = "") -> bool:
    """Store an alert once; returns True if it was new."""
    with _conn() as c:
        try:
            cur = c.execute("INSERT INTO alerts(key, created_at, kind, level, title, body, link, sent_telegram) "
                            "VALUES (?,?,?,?,?,?,?,0)",
                            (key, datetime.now().isoformat(timespec="seconds"), kind, level, title, body, link))
        except sqlite3.IntegrityError:
            return False
        if _send_telegram(f"{title}\n{body}"):
            c.execute("UPDATE alerts SET sent_telegram=1 WHERE id=?", (cur.lastrowid,))
    return True


def check_suggestions(rows: list[dict], settings: dict) -> int:
    if not settings.get("alerts_enabled", True):
        return 0
    n = 0
    for r in rows:
        conf = r["confidence"]["probability"]
        if conf < settings.get("alert_min_confidence", 0.6) or r.get("blocked"):
            continue
        if r.get("risk") and not r["risk"]["allowed"]:
            continue
        s, o = r["signal"], r.get("option")
        contract = f"{o['strike']:g} {o['option_type']} {o['expiry']}" if o else ("LONG" if s["direction"] == 1 else "SHORT")
        title = f"New setup: {s['symbol']} {contract} ({round(conf * 100)}% confidence)"
        body = (f"{s['strategy'].replace('_', ' ')} · entry {s['entry']:.2f} · stop {s['stop']:.2f} · T1 {s['target1']:.2f}"
                + (f" · premium ~{o['premium_entry']}" if o else ""))
        n += raise_alert(f"sig|{r['id']}", "suggestion", "info", title, body, "/")
    return n


def check_paper(marked_trades: list[dict], settings: dict) -> int:
    if not settings.get("alerts_enabled", True):
        return 0
    n = 0
    for t in marked_trades:
        if t["status"] != "open" or t["level_status"] not in PAPER_LEVELS:
            continue
        contract = f"{t['strike']:g} {t['option_type']}" if t["instrument"] == "OPTION" else "stock"
        title = f"Paper trade {t['symbol']} {contract}: {t['level_status']}"
        body = (f"spot {t['spot']} · now {t['current_price']} vs entry {t['entry_price']} · "
                f"P&L {t['pnl']:+,.0f}" if t.get("pnl") is not None else "")
        n += raise_alert(f"paper|{t['id']}|{t['level_status']}", "paper", PAPER_LEVELS[t["level_status"]], title, body, "/paper")
    return n


def recent(after_id: int = 0, limit: int = 50) -> list[dict]:
    with _conn() as c:
        c.row_factory = sqlite3.Row
        rows = c.execute("SELECT * FROM alerts WHERE id > ? ORDER BY id DESC LIMIT ?", (after_id, limit)).fetchall()
    return [dict(r) for r in rows]


def telegram_enabled() -> bool:
    return _telegram_config() is not None
