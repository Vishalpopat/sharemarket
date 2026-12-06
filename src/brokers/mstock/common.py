"""Logic shared by mStock Type A and Type B: session reuse, throttling, scrip master, symbol lookup.

Endpoints and request shapes follow the official SDKs (github.com/MiraeAsset-mStock/pytradingapi-typeA
and -typeB). Deliberate differences from the SDKs: TLS certificate verification stays ON, data calls are
throttled to the documented 1 request/second, and the daily access token is cached between runs.
Order placement is blocked in code: see src/safety.py (allowlisted read-only endpoints only).
"""
from __future__ import annotations

import io
import json
import logging
import os
import threading
import time
from abc import ABC, abstractmethod
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Optional

import pandas as pd
import requests

from ..base import CANDLE_COLUMNS, IST, NotSupported, OptionChain, empty_candles
from ...safety import ReadOnlyAdapter, block_orders, check_broker_request
from .auth import NeedsTotp, clear_session, load_session, save_session, totp_now

log = logging.getLogger(__name__)
BASE_URL = "https://api.mstock.trade/openapi/"
CACHE = Path(__file__).resolve().parents[3] / "data" / "mstock"

# Engine symbol -> candidate trading symbols for indices in the scrip master.
INDEX_ALIASES = {
    "NIFTY": ["NIFTY 50", "NIFTY"],
    "BANKNIFTY": ["NIFTY BANK", "BANKNIFTY"],
    "FINNIFTY": ["NIFTY FIN SERVICE", "FINNIFTY"],
    "MIDCPNIFTY": ["NIFTY MID SELECT", "MIDCPNIFTY"],
    "SENSEX": ["SENSEX"],
    "INDIAVIX": ["INDIA VIX", "INDIAVIX"],
}

# Column name variants seen across broker scrip masters (Kite-style for A, SmartAPI-style for B).
COLS = {
    "symbol": ("tradingsymbol", "trading_symbol", "symbol"),
    "token": ("exchange_token", "token", "symboltoken", "security_token", "instrument_token"),
    "exchange": ("exchange", "exch_seg", "exch"),
    "name": ("name", "underlying"),
    "type": ("instrument_type", "instrumenttype"),
    "expiry": ("expiry",),
    "strike": ("strike",),
    "lot": ("lot_size", "lotsize"),
}
OPTION_TYPES = {"CE", "PE", "OPTIDX", "OPTSTK"}

# Index security tokens, used when the scrip master has no index rows (Type B omits them).
# Verified against the live Type B quote API: these return Nifty 50, Nifty Bank, India VIX, etc.
INDEX_TOKENS = {"NIFTY": "26000", "BANKNIFTY": "26009", "INDIAVIX": "26017", "FINNIFTY": "26037", "MIDCPNIFTY": "26074"}


class MStockError(Exception):
    pass


class MStockBase(ABC):
    kind: str = ""          # "A" | "B"
    name: str = "mstock"
    # Max calendar days per historical request (conservative; long ranges are chunked).
    CHUNK_DAYS = {"1m": 25, "5m": 60, "15m": 90, "1h": 180, "1d": 1500}

    def __init__(self, api_key: str, username: str, password: str, totp_secret: Optional[str] = None, timeout: int = 15):
        self.api_key = api_key
        self.username = username
        self.password = password
        self.totp_secret = totp_secret or None
        self.timeout = timeout
        self.http = requests.Session()
        # Transport-level guard: even a hand-built request on this session can only reach read-only endpoints.
        self.http.mount("https://api.mstock.trade/", ReadOnlyAdapter())
        self.http.mount("http://api.mstock.trade/", ReadOnlyAdapter())
        self.access_token: Optional[str] = load_session(self.kind, api_key)
        self._data_lock = threading.Lock()
        self._login_lock = threading.Lock()
        self._login_blocked_until = 0.0
        self._logged_in_at = 0.0
        self.last_login_error: Optional[str] = None
        self._last_data_call = 0.0
        self._master: Optional[pd.DataFrame] = None
        self.name = f"mstock_{self.kind.lower()}"

    @classmethod
    def from_env(cls) -> "MStockBase":
        k = cls.kind
        key = os.getenv(f"MSTOCK_TYPE{k}_API_KEY") or os.getenv("MSTOCK_API_KEY")
        user, pwd = os.getenv("MSTOCK_USERNAME"), os.getenv("MSTOCK_PASSWORD")
        missing = [n for n, v in ((f"MSTOCK_TYPE{k}_API_KEY", key), ("MSTOCK_USERNAME", user), ("MSTOCK_PASSWORD", pwd)) if not v]
        if missing:
            raise MStockError(f"Missing in .env: {', '.join(missing)}")
        return cls(key, user, pwd, os.getenv("MSTOCK_TOTP_SECRET"))

    # ------------------------------------------------------------------ http
    @abstractmethod
    def _headers(self) -> dict: ...

    def _public_headers(self) -> dict:
        """Headers for unauthenticated (login) calls."""
        return {"X-Mirae-Version": "1"}

    @abstractmethod
    def _is_error(self, body: dict) -> bool: ...

    def _throttle(self) -> None:
        with self._data_lock:
            wait = 1.05 - (time.monotonic() - self._last_data_call)
            if wait > 0:
                time.sleep(wait)
            self._last_data_call = time.monotonic()

    def _call(self, method: str, path: str, *, form=None, json_body=None, params=None, auth: bool = True,
              data_api: bool = False, extra_headers: Optional[dict] = None):
        check_broker_request(method, path)  # read-only allowlist: refuses order/position endpoints
        if auth and not self.access_token:
            self.login()
        if data_api:
            self._throttle()
        headers = self._headers() if auth else self._public_headers()
        headers.update(extra_headers or {})
        if json_body is not None:
            headers["Content-Type"] = "application/json"
        resp = self.http.request(method, BASE_URL + path, data=form, json=json_body, params=params,
                                 headers=headers, timeout=self.timeout)
        ctype = resp.headers.get("content-type", "")
        if "json" in ctype:
            body = resp.json()
            if isinstance(body, list):
                # Data lists (e.g. the Type B scrip master) are returned whole; a one-item
                # [{"status": ...}] envelope is unwrapped.
                if len(body) == 1 and isinstance(body[0], dict) and "status" in body[0]:
                    body = body[0]
                else:
                    resp.raise_for_status()
                    return body
            if self._is_error(body) or resp.status_code in (401, 403):
                if resp.status_code in (401, 403) or body.get("error_type") == "TokenException":
                    clear_session(self.kind)
                    self.access_token = None
                    if auth and time.time() - self._logged_in_at < 120:
                        # A token that is rejected right after login means login itself is not working:
                        # stop automatic logins so this can never become a login/401 loop.
                        self.last_login_error = f"new session rejected by {path}"
                        self._login_blocked_until = time.time() + self.LOGIN_COOLDOWN
                msg = body.get("message") or body.get("error_type") or resp.status_code
                raise MStockError(f"{path}: {msg} ({body.get('errorcode') or body.get('error_type') or resp.status_code})")
            resp.raise_for_status()
            return body
        resp.raise_for_status()
        return resp.content

    # ------------------------------------------------------------------ auth
    LOGIN_NEEDS_TOTP = True  # Type A always verifies a TOTP; Type B may not need one

    @abstractmethod
    def _do_login(self, totp_code: Optional[str]) -> str:
        """Run the type-specific login and return the access token."""

    LOGIN_COOLDOWN = 30 * 60  # seconds without automatic retries after a failed login

    def login(self, totp_code: Optional[str] = None) -> None:
        """Log in at most once at a time. After a failure, automatic (TOTP-secret) logins pause for
        LOGIN_COOLDOWN so a broken login can never turn into a burst of attempts against the account.
        An explicit code typed by the user is still allowed, one attempt at a time."""
        with self._login_lock:
            if self.access_token and not totp_code:
                return  # another thread logged in while we waited
            if not totp_code:
                if time.time() < self._login_blocked_until:
                    if self._login_blocked_until == float("inf"):
                        raise MStockError(f"Automatic login disabled after: {self.last_login_error}. "
                                          "Resolve it with mStock, then log in once with a TOTP code.")
                    mins = int((self._login_blocked_until - time.time()) // 60) + 1
                    raise MStockError(f"Automatic login paused for {mins} more min after: {self.last_login_error}")
                if not self.totp_secret and self.LOGIN_NEEDS_TOTP:
                    raise NeedsTotp(f"mStock Type {self.kind} session expired: enter today's TOTP code (or set MSTOCK_TOTP_SECRET)")
            self.access_token = None
            try:
                token = self._do_login(totp_code or (totp_now(self.totp_secret) if self.totp_secret else None))
                if not token:
                    raise MStockError("Login returned no access token")
            except Exception as e:
                self.last_login_error = str(e)
                hard = any(k in str(e).upper() for k in ("RESTRICTED", "429", "TOO MANY", "LOCK", "BLOCK"))
                # Account-level refusals and rate limits: never retry automatically (only a manual code can).
                self._login_blocked_until = float("inf") if hard else time.time() + self.LOGIN_COOLDOWN
                log.warning("mStock Type %s login failed; automatic login %s: %s", self.kind,
                            "disabled until a manual login" if hard else f"paused {self.LOGIN_COOLDOWN // 60} min", e)
                raise
            self.access_token = token
            self._logged_in_at = time.time()
            self.last_login_error = None
            self._login_blocked_until = 0.0
            save_session(self.kind, self.api_key, token)
            log.info("mStock Type %s login ok", self.kind)

    @property
    def logged_in(self) -> bool:
        return bool(self.access_token)

    # ------------------------------------------------------------------ scrip master
    @abstractmethod
    def _master_path(self) -> str: ...

    def instruments(self, refresh: bool = False) -> pd.DataFrame:
        """Scrip master (all exchanges), cached on disk once per day."""
        if self._master is not None and not refresh:
            return self._master
        CACHE.mkdir(parents=True, exist_ok=True)
        path = CACHE / f"scripmaster_{self.kind}_{date.today():%Y%m%d}.csv"
        if refresh or not path.exists():
            raw = self._call("GET", self._master_path())
            if isinstance(raw, (dict, list)):  # Type B returns JSON rows
                rows = raw if isinstance(raw, list) else (raw.get("data") if isinstance(raw.get("data"), list) else None)
                if rows is None:
                    raise MStockError("Unexpected scrip master format; run scripts/mstock_probe.py")
                pd.DataFrame(rows).to_csv(path, index=False)
            else:
                path.write_bytes(raw)
            for old in CACHE.glob(f"scripmaster_{self.kind}_*.csv"):
                if old != path:
                    old.unlink(missing_ok=True)
        df = pd.read_csv(path, low_memory=False)
        df.columns = [c.strip().lower() for c in df.columns]
        self._master = df
        return df

    def underlying_col(self) -> str:
        """Column holding the underlying of F&O rows ('name' in Type A; Type B overrides)."""
        return self.col("name")

    def col(self, field: str) -> str:
        cols = self.instruments().columns
        for n in COLS[field]:
            if n in cols:
                return n
        raise MStockError(f"Scrip master has none of {COLS[field]}; columns are {list(cols)}")

    def _row(self, symbol: str) -> pd.Series:
        m = self.instruments()
        ts, ex = self.col("symbol"), self.col("exchange")
        sym = symbol.upper()
        exchanges = ["BSE"] if sym == "SENSEX" else ["NSE"]
        for n in INDEX_ALIASES.get(sym, [sym, f"{sym}-EQ"]):
            hit = m[(m[ts].astype(str).str.upper() == n) & (m[ex].astype(str).str.upper().isin(exchanges))]
            if len(hit) > 1 and any(c in m.columns for c in COLS["type"]):
                t = self.col("type")
                pref = hit[~hit[t].astype(str).str.upper().isin(OPTION_TYPES | {"FUTIDX", "FUTSTK"})]
                hit = pref if len(pref) else hit
            if len(hit):
                return hit.iloc[0]
        raise MStockError(f"{symbol} not found in mStock scrip master")

    def resolve(self, symbol: str) -> tuple[str, str]:
        """Engine symbol -> (exchange, security token) of the underlying (index or NSE equity)."""
        try:
            row = self._row(symbol)
        except MStockError:
            if symbol.upper() in INDEX_TOKENS:
                return "NSE", INDEX_TOKENS[symbol.upper()]
            raise
        tok = row[self.col("token")]
        return str(row[self.col("exchange")]).upper(), str(int(tok)) if isinstance(tok, float) else str(tok)

    def _options(self, symbol: str) -> pd.DataFrame:
        m = self.instruments()
        name, typ = self.underlying_col(), self.col("type")
        return m[(m[name].astype(str).str.upper() == symbol.upper()) & (m[typ].astype(str).str.upper().isin(OPTION_TYPES))]

    def lot_size(self, symbol: str) -> Optional[int]:
        try:
            opts = self._options(symbol)
            lots = pd.to_numeric(opts[self.col("lot")], errors="coerce").dropna()
            return int(lots.mode().iloc[0]) if len(lots) else None
        except MStockError:
            return None

    def expiries(self, symbol: str) -> list[date]:
        try:
            exp = pd.to_datetime(self._options(symbol)[self.col("expiry")], errors="coerce", dayfirst=True).dropna()
        except MStockError:
            return []
        return sorted(d for d in exp.dt.date.unique() if d >= date.today())

    # ------------------------------------------------------------------ candles
    @abstractmethod
    def _historical_chunk(self, exchange: str, token: str, interval: str, start: date, end: date) -> pd.DataFrame: ...

    @staticmethod
    def candles_from_rows(rows: list) -> pd.DataFrame:
        if not rows:
            return empty_candles()
        df = pd.DataFrame([r[:6] for r in rows], columns=["ts", *CANDLE_COLUMNS])
        # Stamps come as "2025-01-06T09:45:00+05" (A, offset truncated) or "2025-02-01 09:45" (B).
        # The wall-clock part is IST in both cases.
        df["ts"] = pd.to_datetime(df["ts"].astype(str).str.replace("T", " ").str.slice(0, 19), format="mixed").dt.tz_localize(IST)
        df = df.set_index("ts").astype(float).sort_index()
        df.index.name = "ts"
        return df[~df.index.duplicated(keep="last")]

    def historical(self, symbol: str, interval: str, start: datetime, end: datetime) -> pd.DataFrame:
        if interval not in self.CHUNK_DAYS:
            raise ValueError(f"Unsupported interval {interval}")
        exchange, token = self.resolve(symbol)
        frames = []
        cur, last = pd.Timestamp(start).date(), pd.Timestamp(end).date()
        step = timedelta(days=self.CHUNK_DAYS[interval])
        while cur <= last:
            to = min(cur + step, last)
            frames.append(self._historical_chunk(exchange, token, interval, cur, to))
            cur = to + timedelta(days=1)
        frames = [f for f in frames if not f.empty]
        if not frames:
            return empty_candles()
        df = pd.concat(frames).sort_index()
        df = df[~df.index.duplicated(keep="last")]
        if interval == "1d":
            df.index = df.index.normalize()
        return df

    # ------------------------------------------------------------------ option chain
    def option_chain(self, underlying: str, expiry: Optional[date] = None) -> OptionChain:
        # getoptionchainmaster / GetOptionChain response formats are not documented in the SDKs.
        # Enabled once scripts/mstock_probe.py has captured real responses.
        raise NotSupported("mStock option chain parsing not wired yet (run scripts/mstock_probe.py)")

    # Read-only app: every order action is refused (see src/safety.py). Not configurable.
    place_order = staticmethod(block_orders)
    modify_order = staticmethod(block_orders)
    cancel_order = staticmethod(block_orders)
    exit_position = staticmethod(block_orders)
