"""Tradable underlyings and their F&O contract specs.

Lot sizes and expiry rules here are defaults only. NSE revises them a few times a year, so when a
broker instrument master is available (mStock scrip master) it overrides these values.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, replace


@dataclass(frozen=True)
class Underlying:
    symbol: str          # engine symbol
    yahoo: str           # Yahoo Finance ticker (fallback data source)
    kind: str            # "INDEX" | "EQ"
    lot_size: int
    strike_step: float
    weekly_expiry: bool  # False -> monthly only
    expiry_weekday: int  # 0=Mon ... 4=Fri


INDICES: dict[str, Underlying] = {
    "NIFTY": Underlying("NIFTY", "^NSEI", "INDEX", 65, 50, True, 1),
    "BANKNIFTY": Underlying("BANKNIFTY", "^NSEBANK", "INDEX", 30, 100, False, 1),
    "FINNIFTY": Underlying("FINNIFTY", "NIFTY_FIN_SERVICE.NS", "INDEX", 60, 50, False, 1),
    "MIDCPNIFTY": Underlying("MIDCPNIFTY", "NIFTY_MID_SELECT.NS", "INDEX", 120, 25, False, 1),
    "SENSEX": Underlying("SENSEX", "^BSESN", "INDEX", 20, 100, True, 3),
}

# Liquid F&O stocks. Lot sizes vary per stock and change often; 0 means "unknown until the broker
# master is loaded" and position sizing will refuse to size the trade.
_FNO_STOCKS = [
    "RELIANCE", "HDFCBANK", "ICICIBANK", "INFY", "TCS", "SBIN", "AXISBANK", "KOTAKBANK", "LT", "ITC",
    "BHARTIARTL", "HINDUNILVR", "BAJFINANCE", "MARUTI", "TATAMOTORS", "M&M", "SUNPHARMA", "TATASTEEL",
    "ADANIENT", "HCLTECH", "WIPRO", "TITAN", "ASIANPAINT", "ULTRACEMCO", "NTPC", "POWERGRID", "ONGC",
    "COALINDIA", "JSWSTEEL", "HINDALCO",
]


STOCKS: dict[str, Underlying] = {
    s: Underlying(s, f"{s}.NS", "EQ", 0, 0, False, 1) for s in _FNO_STOCKS
}


_lots_cache: tuple[float, dict[str, int]] = (0.0, {})


def nse_lots() -> dict[str, int]:
    """Official NSE F&O lot sizes (refreshed weekly on disk, memoised for an hour here)."""
    global _lots_cache
    if time.time() - _lots_cache[0] > 3600:
        try:
            from .categories import fno_lots
            _lots_cache = (time.time(), fno_lots())
        except Exception:
            _lots_cache = (time.time(), _lots_cache[1])
    return _lots_cache[1]


def get(symbol: str) -> Underlying:
    symbol = symbol.upper()
    if symbol in INDICES:
        u = INDICES[symbol]
    else:
        u = STOCKS.get(symbol) or Underlying(symbol, f"{symbol}.NS", "EQ", 0, 0, False, 1)
    lot = nse_lots().get(symbol)
    return replace(u, lot_size=lot) if lot and lot != u.lot_size else u


def all_symbols() -> list[str]:
    return list(INDICES) + list(STOCKS)


def stock_strike_step(price: float) -> float:
    """NSE stock option strike intervals roughly scale with price."""
    if price < 100:
        return 1
    if price < 250:
        return 2.5
    if price < 500:
        return 5
    if price < 1000:
        return 10
    if price < 2500:
        return 20
    if price < 5000:
        return 50
    return 100
