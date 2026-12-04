"""mStock session handling shared by Type A and Type B.

The access token is valid for the trading day (max 12h), so it is cached in a gitignored file per API
type and reused. TOTP codes are generated locally (RFC 6238) from the TOTP secret when it is set;
otherwise the caller must pass the 6-digit code from the authenticator app.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import struct
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Optional
from zoneinfo import ZoneInfo

SESSION_FILE = Path(__file__).resolve().parents[3] / ".mstock_session.json"
IST = ZoneInfo("Asia/Kolkata")


class NeedsTotp(Exception):
    """No valid session and no TOTP secret configured: ask the user for the 6-digit code."""


def totp_now(secret_b32: str, at: Optional[float] = None, digits: int = 6, step: int = 30) -> str:
    clean = secret_b32.replace(" ", "").upper()
    key = base64.b32decode(clean + "=" * (-len(clean) % 8))
    counter = int((at if at is not None else time.time()) // step)
    mac = hmac.new(key, struct.pack(">Q", counter), hashlib.sha1).digest()
    offset = mac[-1] & 0x0F
    code = (struct.unpack(">I", mac[offset:offset + 4])[0] & 0x7FFFFFFF) % (10 ** digits)
    return str(code).zfill(digits)


def _read() -> dict:
    if not SESSION_FILE.exists():
        return {}
    try:
        data = json.loads(SESSION_FILE.read_text())
        return data if isinstance(data, dict) and "access_token" not in data else {}
    except ValueError:
        return {}


def load_session(kind: str, api_key: str) -> Optional[str]:
    s = _read().get(kind)
    if not s:
        return None
    created = datetime.fromisoformat(s["created_at"])
    now = datetime.now(IST)
    if s.get("api_key_tail") != api_key[-4:] or created.date() != now.date() or now - created > timedelta(hours=11, minutes=30):
        return None
    return s["access_token"]


def save_session(kind: str, api_key: str, access_token: str) -> None:
    data = _read()
    data[kind] = {"access_token": access_token, "created_at": datetime.now(IST).isoformat(), "api_key_tail": api_key[-4:]}
    SESSION_FILE.write_text(json.dumps(data))


def clear_session(kind: str) -> None:
    data = _read()
    data.pop(kind, None)
    SESSION_FILE.write_text(json.dumps(data))
