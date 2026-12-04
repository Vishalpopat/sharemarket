"""mStock (Mirae Asset) Trading API clients, Type A and Type B, behind the BrokerClient interface."""
from __future__ import annotations

from datetime import date

import pandas as pd

from .auth import NeedsTotp
from .common import CACHE, MStockBase, MStockError


class MStockTypeA(MStockBase):
    """Kite-style API: form-encoded POSTs, GET with path params, 'token api_key:access_token' auth."""
    kind = "A"
    INTERVALS = {"1m": "minute", "5m": "5minute", "15m": "15minute", "1h": "60minute", "1d": "day"}

    def _headers(self) -> dict:
        h = {"X-Mirae-Version": "1"}
        if self.access_token:
            h["Authorization"] = f"token {self.api_key}:{self.access_token}"
        return h

    def _is_error(self, body: dict) -> bool:
        return body.get("status") == "error"

    def _do_login(self, totp_code: str) -> str:
        self._call("POST", "typea/connect/login", form={"username": self.username, "password": self.password}, auth=False)
        body = self._call("POST", "typea/session/verifytotp", form={"api_key": self.api_key, "totp": totp_code}, auth=False)
        return (body.get("data") or {}).get("access_token")

    def _master_path(self) -> str:
        return "typea/instruments/scriptmaster"

    def _historical_chunk(self, exchange, token, interval, start: date, end: date) -> pd.DataFrame:
        body = self._call("GET", f"typea/instruments/historical/{exchange}/{token}/{self.INTERVALS[interval]}",
                          params={"from": start.isoformat(), "to": end.isoformat()}, data_api=True)
        return self.candles_from_rows(((body or {}).get("data") or {}).get("candles") or [])

    def quote(self, symbols: list[str]) -> dict[str, float]:
        ts = self.col("symbol")
        keys = {}
        for s in symbols:
            row = self._row(s)
            keys[f"{str(row[self.col('exchange')]).upper()}:{row[ts]}"] = s
        body = self._call("GET", "typea/instruments/quote/ltp", params=[("i", k) for k in keys])
        out = {}
        for k, v in (body.get("data") or {}).items():
            if isinstance(v, dict) and v.get("last_price") is not None and k in keys:
                out[keys[k]] = float(v["last_price"])
        return out


class MStockTypeB(MStockBase):
    """SmartAPI-style API: JSON POSTs, 'X-PrivateKey' + 'Bearer' auth, login -> refresh token -> TOTP."""
    kind = "B"
    INTERVALS = {"1m": "ONE_MINUTE", "5m": "FIVE_MINUTE", "15m": "FIFTEEN_MINUTE", "1h": "ONE_HOUR", "1d": "ONE_DAY"}

    def _headers(self) -> dict:
        h = {"X-Mirae-Version": "1", "X-PrivateKey": self.api_key}
        if self.access_token:
            h["Authorization"] = f"Bearer {self.access_token}"
        return h

    def _is_error(self, body: dict) -> bool:
        return str(body.get("status")).lower() == "false"

    def _do_login(self, totp_code: str) -> str:
        # Per docs/v1/typeB/User: login carries only X-Mirae-Version + JSON body; verifytotp adds X-PrivateKey.
        login = self._call("POST", "typeb/connect/login", auth=False,
                           json_body={"clientcode": self.username, "password": self.password, "totp": "", "state": ""})
        data = login.get("data") or {}
        refresh = data.get("refreshToken") or data.get("jwtToken")
        if not refresh:
            raise MStockError("Type B login returned no refresh token")
        body = self._call("POST", "typeb/session/verifytotp", auth=False,
                          extra_headers={"X-PrivateKey": self.api_key},
                          json_body={"refreshToken": refresh, "totp": totp_code})
        return (body.get("data") or {}).get("jwtToken")

    def _master_path(self) -> str:
        return "typeb/instruments/OpenAPIScripMaster"

    def _historical_chunk(self, exchange, token, interval, start: date, end: date) -> pd.DataFrame:
        body = self._call("POST", "typeb/instruments/historical", data_api=True, json_body={
            "exchange": exchange, "symboltoken": token, "interval": self.INTERVALS[interval],
            "fromdate": start.strftime("%d-%m-%Y"), "todate": end.strftime("%d-%m-%Y"),
        })
        return self.candles_from_rows(((body or {}).get("data") or {}).get("candles") or [])

    def quote(self, symbols: list[str]) -> dict[str, float]:
        by_ex: dict[str, list[str]] = {}
        back = {}
        for s in symbols:
            ex, tok = self.resolve(s)
            by_ex.setdefault(ex, []).append(tok)
            back[(ex, tok)] = s
        body = self._call("POST", "typeb/instruments/quote", json_body={"mode": "LTP", "exchangeTokens": by_ex})
        out = {}
        data = body.get("data") or {}
        for item in (data.get("fetched") or []) if isinstance(data, dict) else []:
            key = (str(item.get("exchange", "")).upper(), str(item.get("symbolToken") or item.get("symboltoken")))
            if key in back and item.get("ltp") is not None:
                out[back[key]] = float(item["ltp"])
        return out


def make_client(kind: str) -> MStockBase:
    kind = kind.upper()
    if kind == "A":
        return MStockTypeA.from_env()
    if kind == "B":
        return MStockTypeB.from_env()
    raise ValueError("mStock API type must be A or B")


# Backwards-compatible name used elsewhere.
MStockClient = MStockTypeA

__all__ = ["MStockTypeA", "MStockTypeB", "MStockBase", "MStockError", "NeedsTotp", "make_client", "CACHE", "MStockClient"]
