"""Hard safety guard: this app is read-only. It never places, modifies, cancels or exits a real order.

Everything that talks to a broker goes through the checks below, in layers:

1. ``ORDERS_ENABLED`` is a code constant, deliberately not read from settings, ``.env`` or the UI, so no
   configuration change, API call or bug elsewhere can switch trading on.
2. Every broker's ``place_order`` / ``modify_order`` / ``cancel_order`` / ``exit_position`` raises
   ``TradingDisabled`` (see ``block_orders``).
3. Every mStock HTTP request is checked against an allowlist of read-only endpoints (login, scrip master,
   quotes, history, option chain) before it is sent: ``check_broker_request``, used by the client's request
   helper.
4. The same check is mounted as a transport adapter on the mStock HTTP session (``ReadOnlyAdapter``), so a
   request built by hand on that session is refused too, not only those made through the helper.
5. Tests assert all of the above, scan the source for order endpoints and check that the web API exposes no
   order route.

Paper ("virtual") trades are local records in data/paper.db and never reach a broker.

Turning order placement on is a deliberate future change: it needs a code edit here, new tests and an
explicit per-order confirmation in the UI. Do not add a setting or environment variable for it.
"""
from __future__ import annotations

import re
from urllib.parse import urlsplit

from requests.adapters import HTTPAdapter

ORDERS_ENABLED = False  # code constant on purpose; see module docstring

READ_ONLY_MESSAGE = ("Order placement is disabled: this app only suggests trades. "
                     "Place any real order yourself in your broker's app.")


class TradingDisabled(RuntimeError):
    """Raised for any attempt to place, modify, cancel or exit a real order."""


def block_orders(*_args, **_kwargs):
    """Stand-in for every order method on every broker."""
    raise TradingDisabled(READ_ONLY_MESSAGE)


# Read-only mStock endpoints the app may call: (HTTP method, path regex relative to /openapi/).
# Some data endpoints use POST (Type B quote/history) but only read data.
_ALLOWED = [
    ("POST", r"type[ab]/connect/login"),
    ("POST", r"type[ab]/session/verifytotp"),
    ("POST", r"typeb/session/token"),
    ("GET", r"typea/instruments/scriptmaster"),
    ("GET", r"typea/instruments/historical/[A-Za-z]+/[\w-]+/\w+"),
    ("GET", r"typea/instruments/quote(/(ltp|ohlc))?"),
    ("GET", r"typeb/instruments/OpenAPIScripMaster"),
    ("POST", r"typeb/instruments/quote"),
    ("POST", r"typeb/instruments/historical"),
    ("GET", r"type[ab]/getoptionchainmaster/\w+(/\w+/\w+)?"),
    ("GET", r"type[ab]/GetOptionChain/\w+/\w+/\w+"),
    # Read-only views of the account (Type B docs: Portfolio / Position pages). Never convertposition.
    ("GET", r"typeb/portfolio/holdings"),
    ("GET", r"typeb/portfolio/positions"),
]
_ALLOWED_RE = [(m, re.compile(p + r"/?", re.IGNORECASE)) for m, p in _ALLOWED]

# Defence in depth: words that never belong in a read-only call, even if an allowlist entry were too broad.
_FORBIDDEN = re.compile(r"order|gtt|basket|squareoff|square-off|exit|modify|cancel|convert|margin/place|trade/",
                        re.IGNORECASE)

_PREFIX = "/openapi/"


def check_broker_request(method: str, path: str) -> None:
    """Raise TradingDisabled unless (method, path) is a known read-only mStock endpoint.

    ``path`` is either relative to /openapi/ (e.g. "typeb/instruments/quote") or a full URL.
    """
    if "://" in path:
        path = urlsplit(path).path
    if path.startswith(_PREFIX):
        path = path[len(_PREFIX):]
    path = path.lstrip("/").split("?", 1)[0]
    method = method.upper()
    if _FORBIDDEN.search(path):
        raise TradingDisabled(f"Blocked broker call {method} {path}: {READ_ONLY_MESSAGE}")
    if not any(m == method and rx.fullmatch(path) for m, rx in _ALLOWED_RE):
        raise TradingDisabled(f"Blocked broker call {method} {path}: not a known read-only endpoint. "
                              "Add it to the allowlist in src/safety.py only if it cannot change orders "
                              "or positions.")


class ReadOnlyAdapter(HTTPAdapter):
    """Transport-level guard: refuses any request on the session that is not a read-only endpoint."""

    def send(self, request, *args, **kwargs):
        check_broker_request(request.method or "GET", request.url or "")
        return super().send(request, *args, **kwargs)
