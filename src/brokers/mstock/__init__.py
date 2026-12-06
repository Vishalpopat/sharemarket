"""mStock (Mirae Asset) Trading API clients, Type A and Type B, behind the BrokerClient interface."""
from __future__ import annotations

from datetime import date
from typing import Optional

import pandas as pd

from ..base import NotSupported, OptionChain, OptionQuote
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
    # The API returns at most 1000 candles per request: calendar-day chunks that stay under that.
    CHUNK_DAYS = {"1m": 3, "5m": 14, "15m": 40, "1h": 140, "1d": 1300}

    def _headers(self) -> dict:
        h = {"X-Mirae-Version": "1", "X-PrivateKey": self.api_key}
        if self.access_token:
            h["Authorization"] = f"Bearer {self.access_token}"
        return h

    def _is_error(self, body: dict) -> bool:
        return str(body.get("status")).lower() == "false"

    def underlying_col(self) -> str:
        # Type B scrip master: 'symbol' is the underlying (RELIANCE), 'name' the contract (RELIANCE27JAN1730CE).
        return "symbol"

    def _do_login(self, totp_code: Optional[str]) -> str:
        # Per docs/v1/typeB/User: login carries only X-Mirae-Version + JSON body; verifytotp adds X-PrivateKey.
        # The login jwtToken is only a pre-verification token (data calls with it fail IA401); with TOTP
        # enabled it is exchanged at verifytotp for the real session token.
        login = self._call("POST", "typeb/connect/login", auth=False,
                           json_body={"clientcode": self.username, "password": self.password, "totp": "", "state": ""})
        data = login.get("data") or {}
        refresh = data.get("refreshToken") or data.get("jwtToken")
        if not refresh:
            raise MStockError("Type B login returned no session or refresh token")
        if not totp_code:
            raise NeedsTotp("mStock Type B needs today's TOTP code to finish login (or set MSTOCK_TOTP_SECRET)")
        body = self._call("POST", "typeb/session/verifytotp", auth=False,
                          extra_headers={"X-PrivateKey": self.api_key},
                          json_body={"refreshToken": refresh, "totp": totp_code})
        return (body.get("data") or {}).get("jwtToken")

    def _master_path(self) -> str:
        return "typeb/instruments/OpenAPIScripMaster"

    def _historical_chunk(self, exchange, token, interval, start: date, end: date) -> pd.DataFrame:
        body = self._call("POST", "typeb/instruments/historical", data_api=True, json_body={
            "exchange": exchange, "symboltoken": token, "interval": self.INTERVALS[interval],
            "fromdate": start.strftime("%Y-%m-%d 09:15"), "todate": end.strftime("%Y-%m-%d 15:30"),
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


    CHAIN_STRIKES_EACH_SIDE = 12

    def option_chain(self, underlying: str, expiry: Optional[date] = None) -> OptionChain:
        """Live chain from the scrip master (contracts) plus one batch LTP quote.

        Type B's REST quote has no OI/volume (those are WebSocket-only), so oi/volume stay None and the
        app's liquidity check falls back to the latest NSE bhavcopy. IV is derived from the LTP downstream.
        """
        opts = self._options(underlying)
        if opts.empty:
            raise NotSupported(f"No mStock option contracts for {underlying}")
        exp = pd.to_datetime(opts["expiry"], errors="coerce", format="mixed", dayfirst=True).dt.date
        upcoming = sorted(d for d in exp.dropna().unique() if d >= date.today())
        if not upcoming:
            raise NotSupported(f"No live expiry for {underlying}")
        expiry = expiry if expiry in upcoming else upcoming[0]
        rows = opts[exp == expiry].copy()
        rows["k"] = pd.to_numeric(rows["strike"], errors="coerce")
        rows["cp"] = rows["name"].astype(str).str.upper().str[-2:]
        rows = rows[rows["cp"].isin(["CE", "PE"]) & rows["k"].notna()]
        spot = self.quote([underlying]).get(underlying)
        if not spot:
            raise MStockError(f"No spot quote for {underlying}")
        strikes = sorted(rows["k"].unique(), key=lambda k: abs(k - spot))[: 2 * self.CHAIN_STRIKES_EACH_SIDE]
        rows = rows[rows["k"].isin(strikes)]
        tokens = [str(int(t)) if isinstance(t, float) else str(t) for t in rows["token"]]
        ex = str(rows["exch_seg"].iloc[0]).upper()
        body = self._call("POST", "typeb/instruments/quote", data_api=True,
                          json_body={"mode": "LTP", "exchangeTokens": {ex: tokens}})
        data = body.get("data") or {}
        ltp = {str(i.get("symbolToken")): i.get("ltp") for i in (data.get("fetched") or []) if isinstance(data, dict)}
        quotes = [OptionQuote(strike=float(k), option_type=cp, expiry=expiry, ltp=float(ltp[t]))
                  for t, k, cp in zip(tokens, rows["k"], rows["cp"]) if ltp.get(t) not in (None, 0)]
        quotes.sort(key=lambda q: (q.strike, q.option_type))
        return OptionChain(underlying=underlying.upper(), spot=float(spot), expiry=expiry, quotes=quotes)


    # ------------------------------------------------------------ read-only account views
    @staticmethod
    def _f(v) -> float:
        try:
            return float(v)
        except (TypeError, ValueError):
            return 0.0

    def _ltps(self, pairs: list[tuple[str, str]]) -> dict[tuple[str, str], float]:
        by_ex: dict[str, list[str]] = {}
        for ex, tok in pairs:
            if tok:
                by_ex.setdefault(ex, []).append(tok)
        if not by_ex:
            return {}
        body = self._call("POST", "typeb/instruments/quote", data_api=True,
                          json_body={"mode": "LTP", "exchangeTokens": by_ex})
        data = body.get("data") or {}
        return {(str(i.get("exchange", "")).upper(), str(i.get("symbolToken"))): self._f(i.get("ltp"))
                for i in (data.get("fetched") or []) if isinstance(data, dict)}

    def positions(self) -> list[dict]:
        """Open net positions (read-only GET typeb/portfolio/positions), with live LTP and P&L."""
        body = self._call("GET", "typeb/portfolio/positions")
        out = []
        for r in body.get("data") or []:
            qty = int(self._f(r.get("netqty")))
            if qty == 0:
                continue
            inst = str(r.get("instrumenttype") or "").upper()
            ex = str(r.get("exchange") or "NSE").upper()
            if inst.startswith(("OPT", "FUT")):
                ex = "BFO" if ex in ("BSE", "BFO") else "NFO"
            name = str(r.get("symbolname") or r.get("tradingsymbol") or "")
            out.append({
                "symbol": name.split("-")[0].strip().upper(), "name": name, "exchange": ex,
                "token": str(r.get("symboltoken") or ""), "product": r.get("producttype"), "instrument": inst,
                "option_type": (r.get("optiontype") or None) if inst.startswith("OPT") else None,
                "strike": self._f(r.get("strikeprice")) or None, "expiry": r.get("expirydate") or None,
                "qty": qty, "avg_price": self._f(r.get("netprice") or r.get("avgnetprice")),
                "lot_size": int(self._f(r.get("lotsize"))) or None,
            })
        ltp = self._ltps([(p["exchange"], p["token"]) for p in out]) if out else {}
        for p in out:
            p["ltp"] = ltp.get((p["exchange"], p["token"]))
            p["pnl"] = round((p["ltp"] - p["avg_price"]) * p["qty"], 2) if p["ltp"] else None
        return out

    def holdings(self) -> list[dict]:
        """Delivery holdings (read-only GET typeb/portfolio/holdings)."""
        body = self._call("GET", "typeb/portfolio/holdings")
        out = []
        for r in body.get("data") or []:
            qty, avg, ltp = int(self._f(r.get("quantity"))), self._f(r.get("averageprice")), self._f(r.get("ltp"))
            if qty == 0:
                continue
            out.append({"name": r.get("tradingsymbol"), "isin": r.get("isin"), "token": str(r.get("symboltoken") or ""),
                        "qty": qty, "avg_price": avg, "ltp": ltp or None, "close": self._f(r.get("close")) or None,
                        "pnl": round((ltp - avg) * qty, 2) if ltp else None})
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
