"""FastAPI backend for the options signal dashboard.

Run:  .venv\\Scripts\\python -m uvicorn src.api.app:app --reload --port 8000
"""
from __future__ import annotations

import asyncio
import logging
import math
import re
import threading
from contextlib import asynccontextmanager
from datetime import time
from pathlib import Path
from typing import Optional

import pandas as pd
from fastapi import BackgroundTasks, FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from .. import alerts, backtest, gates, indicators as ind, paper, picks as picks_mod, risk as risk_mod
from ..options import structure
from ..options.mapper import map_signal
from ..research import verdicts
from .. import broker_positions, safety
import os

from ..brokers import SOURCES, get_broker, load_env
from ..engine import Engine, Journal, load_settings, resolve_watchlist, save_settings
from ..marketdata import categories, optionchain, universe
from ..marketdata.store import now_ist
from ..strategies import ALL

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("api")

_state: dict = {"source_error": None}


def _initial_broker():
    source = load_settings()["data_source"]
    try:
        return get_broker(source)
    except Exception as e:  # e.g. credentials missing: run on Yahoo and say why
        log.warning("data source %s unavailable (%s); using Yahoo", source, e)
        _state["source_error"] = f"{SOURCES.get(source, source)} unavailable: {e}. Using Yahoo."
        return get_broker("yahoo")


engine = Engine(_initial_broker())
_lock = threading.Lock()
_state |= {"signals": [], "scanned_at": None, "scanning": False, "backtesting": False, "error": None}

SCAN_EVERY_SECONDS = 300


def _clean(o):
    """JSON can't carry NaN/inf; replace them with None."""
    if isinstance(o, float):
        return o if math.isfinite(o) else None
    if isinstance(o, dict):
        return {k: _clean(v) for k, v in o.items()}
    if isinstance(o, list):
        return [_clean(v) for v in o]
    return o


def do_scan() -> None:
    if not _lock.acquire(blocking=False):
        return
    _state["scanning"] = True
    try:
        _state["signals"] = _clean(engine.scan())
        _state["scanned_at"] = now_ist().isoformat()
        _state["error"] = None
        for table in Journal.TABLES:
            Journal(table=table).update_outcomes(engine)
        settings = load_settings()
        marked = _marked(paper.PaperBook().rows())
        alerts.check_suggestions(_with_risk(_state["signals"], marked, settings), settings)
        alerts.check_paper(marked, settings)
        try:
            refresh_picks()
        except Exception:
            log.exception("monthly picks refresh failed")
    except Exception as e:
        log.exception("scan failed")
        _state["error"] = str(e)
    finally:
        _state["scanning"] = False
        _lock.release()


_bt_proc: dict = {"p": None}


def backtests_running() -> bool:
    p = _bt_proc["p"]
    if p is None:
        return False
    if p.poll() is None:
        return True
    _bt_proc["p"] = None
    engine._models = {}  # pick up freshly trained confidence models
    return False


def backtests_stale(max_age_hours: float = 20) -> bool:
    for strat in ALL.values():
        _, at = engine.cached_trades(strat)
        if at is None or (now_ist() - pd.Timestamp(at)).total_seconds() > max_age_hours * 3600:
            return True
    return False


def start_backtests(force: bool = False) -> bool:
    """Run backtests in a separate process (heavy CPU would otherwise starve the API's threads)."""
    if backtests_running():
        return False
    if not force and not backtests_stale():
        return False
    if engine.broker.name != "yahoo" and not getattr(engine.broker, "logged_in", False):
        # The child process would need its own broker login; never trigger extra logins automatically.
        _state["error"] = "Backtests need a logged-in broker session; log in first."
        return False
    from .. import jobs
    _bt_proc["p"] = jobs.spawn("backtest", engine.broker.name)
    log.info("backtests started in process %s", _bt_proc["p"].pid)
    return True


def do_backtests(names: Optional[list[str]] = None, symbols: Optional[list[str]] = None) -> None:
    start_backtests(force=True)


def _market_open() -> bool:
    n = now_ist()
    return n.weekday() < 5 and time(9, 15) <= n.time() <= time(15, 35)


def _startup_backtests():
    try:
        start_backtests()
    except Exception as e:  # keep serving, surface it in status
        log.warning("startup backtests skipped: %s", e)
        _state["error"] = f"Backtests skipped: {e}"


OPTIONCHAIN_AFTER = time(19, 30)  # NSE publishes the day's F&O bhavcopy in the evening
_oc_state = {"last_run_date": None}


def start_optionchain_update() -> bool:
    """Backfill / top up option-chain history in a background thread (never blocks the app)."""
    if optionchain.progress.get("running"):
        return False
    _oc_state["last_run_date"] = now_ist().date()
    threading.Thread(target=optionchain.update, name="optionchain-update", daemon=True).start()
    return True


async def _scheduler():
    start_optionchain_update()  # first run on a new PC downloads the history in the background
    await asyncio.to_thread(_startup_backtests)
    await asyncio.to_thread(do_scan)
    while True:
        await asyncio.sleep(SCAN_EVERY_SECONDS)
        if _market_open():
            await asyncio.to_thread(do_scan)
        n = now_ist()
        if n.weekday() < 5 and n.time() >= OPTIONCHAIN_AFTER and _oc_state["last_run_date"] != n.date():
            start_optionchain_update()


# Read-only app: no route may place, modify or cancel a real order (see src/safety.py).
ORDER_ROUTE = re.compile(r"order|gtt|basket|squareoff|square-off", re.IGNORECASE)


def order_routes(application: FastAPI) -> list[str]:
    return [getattr(r, "path", "") for r in application.routes if ORDER_ROUTE.search(getattr(r, "path", ""))]


@asynccontextmanager
async def lifespan(application: FastAPI):
    bad = order_routes(application)
    if bad or safety.ORDERS_ENABLED:
        raise RuntimeError(f"Refusing to start: order routes {bad} / ORDERS_ENABLED={safety.ORDERS_ENABLED}")
    task = asyncio.create_task(_scheduler())
    yield
    task.cancel()


app = FastAPI(title="Options Signal Engine", lifespan=lifespan)


@app.middleware("http")
async def refuse_order_requests(request, call_next):
    """Defence in depth: any request to an order-like path is refused before routing."""
    if ORDER_ROUTE.search(request.url.path):
        return JSONResponse({"detail": safety.READ_ONLY_MESSAGE}, status_code=403)
    return await call_next(request)


app.add_middleware(CORSMiddleware, allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
                   allow_methods=["*"], allow_headers=["*"])


@app.get("/api/status")
def status():
    return {"broker": engine.broker.name, "broker_label": SOURCES.get(engine.broker.name, engine.broker.name),
            "source_error": _state["source_error"], "broker_logged_in": getattr(engine.broker, "logged_in", True),
            "scanned_at": _state["scanned_at"], "scanning": _state["scanning"],
            "backtesting": backtests_running(), "error": _state["error"], "market_open": _market_open(),
            "now": now_ist().isoformat(), "orders_enabled": safety.ORDERS_ENABLED,
            "read_only_message": safety.READ_ONLY_MESSAGE}


class BrokerLogin(BaseModel):
    totp: str


@app.post("/api/broker/login")
def broker_login(req: BrokerLogin, bg: BackgroundTasks):
    login = getattr(engine.broker, "login", None)
    if not callable(login) or engine.broker.name == "yahoo":
        raise HTTPException(400, "current data source needs no login")
    code = req.totp.strip()
    if not (code.isdigit() and len(code) == 6):
        raise HTTPException(400, "enter the 6-digit code from your authenticator app")
    try:
        login(code)
    except Exception as e:
        raise HTTPException(401, f"login failed: {e}")
    bg.add_task(do_scan)
    return {"ok": True}


def _broker_risk_positions(settings: dict) -> list[dict]:
    """Real account positions for the risk limits (when enabled in Settings); cached, empty without a broker."""
    if not settings.get("include_broker_positions"):
        return []
    return broker_positions.as_risk_positions(broker_positions.fetch(engine))


def _with_risk(rows: list[dict], marked: list[dict], settings: dict) -> list[dict]:
    state = risk_mod.portfolio_state(marked, settings["capital"], broker_positions=_broker_risk_positions(settings))
    return risk_mod.apply_limits([dict(r) for r in rows], state, settings["capital"], settings)


@app.get("/api/signals")
def signals(style: Optional[str] = None):
    rows = _state["signals"]
    if style:
        rows = [r for r in rows if r["signal"]["style"] == style]
    settings = load_settings()
    try:
        rows = _with_risk(rows, _marked(paper.PaperBook().rows()), settings)
    except Exception:
        log.exception("risk annotation failed")
    return _clean({"scanned_at": _state["scanned_at"], "signals": rows})


@app.get("/api/broker/positions")
def broker_account(refresh: bool = False):
    """Read-only view of the real broker account: open positions and holdings (never modifies anything)."""
    return _clean(broker_positions.fetch(engine, max_age=0 if refresh else broker_positions.CACHE_SECONDS))


@app.get("/api/portfolio")
def portfolio():
    settings = load_settings()
    marked = _marked(paper.PaperBook().rows())
    state = risk_mod.portfolio_state(marked, settings["capital"], broker_positions=_broker_risk_positions(settings))
    limits = {k: settings.get(k, v) for k, v in risk_mod.DEFAULT_LIMITS.items()}
    acct = broker_positions.fetch(engine)
    real = {"available": acct["available"], "positions": len(acct["positions"]),
            "counted": bool(settings.get("include_broker_positions")) and acct["available"]}
    return _clean({"state": state, "limits": limits, "capital": settings["capital"], "real": real})


# ------------------------------------------------------------------ monthly picks

_picks_cache: dict = {"key": None, "data": None}


def refresh_picks(force: bool = False) -> dict:
    """Rank the F&O universe and build each pick's option suggestion. Runs after scans (in the background),
    so opening the page only reads the cache."""
    from ..marketdata.categories import fno_stocks
    key = (now_ist().date().isoformat(), engine.broker.name)
    if force or _picks_cache["key"] != key or _picks_cache.get("built") is None:
        base = picks_mod.compute(sorted(fno_stocks()), "yahoo" if engine.broker.name == "yahoo" else engine.broker.name)
        _picks_cache.update(key=key, data=base, built=_build_picks(base))
    return _picks_cache["built"]


@app.get("/api/picks")
def picks_endpoint():
    data = dict(refresh_picks())
    settings = load_settings()
    try:
        data["picks"] = _with_risk(data["picks"], _marked(paper.PaperBook().rows()), settings)
    except Exception:
        log.exception("risk annotation for picks failed")
    return _clean(data)


def _build_picks(base: dict) -> dict:
    settings = load_settings()
    data = dict(base)
    # option suggestion + risk check for each pick (positional, ~20 sessions, stop 1.5 ATR, targets 2R / 3R)
    from ..strategies.base import Signal
    now = now_ist()
    vix_series = engine._vix if engine._vix is not None else engine.vix(refresh=False)
    vix_now = float(vix_series.iloc[-1]) if len(vix_series) else None
    rows = []
    for p in data.get("picks", []):
        try:
            df = engine.candles(p["symbol"], "1d", refresh=False)
            spot, atr = p["spot"], p["atr"]
            sig = Signal(strategy="+".join(p["setups"]), symbol=p["symbol"], style="positional", interval="1d",
                         direction=1, bar_time=df.index[-1], bar_index=len(df) - 1, entry=spot, stop=spot - 1.5 * atr,
                         entry_type="market", t1_r=2.0, t2_r=3.0, valid_bars=1, max_hold_bars=data["hold_sessions"])
            opt = map_signal(sig, spot, df["close"], vix_now, now.to_pydatetime(), settings["capital"], settings["risk_pct"])
            opt = structure.enhance(opt.to_dict(), sig, now.to_pydatetime())
            checks = gates.event_gates(p["symbol"], now.date(), data["hold_sessions"], opt["expiry"])
            for k, label in reversed(list(zip(p["setups"], p["setup_labels"]))):
                v = verdicts.verdict(k, p["symbol"], False)
                if v:
                    checks.insert(0, {**v, "message": f"{label}: {v['message']}"})
            rows.append({**p, "id": f"pick|{p['symbol']}|{data['as_of']}", "signal": sig.to_dict(), "option": opt,
                         "checks": checks, "blocked": False,
                         "confidence": {"probability": max((p["research"][k] or {}).get("win_rate", 0) for k in p["setups"]),
                                        "source": "research backtest (2016-2026, underlying)"}})
        except Exception as e:
            log.info("pick %s skipped: %s", p.get("symbol"), e)
    data["picks"] = rows
    return data


# ------------------------------------------------------------------ events + alerts

@app.get("/api/events")
def events_list():
    from ..marketdata import events as ev
    today = now_ist().date().isoformat()
    return {"events": [e for e in ev.all_events() if e["date"] >= today]}


class EventIn(BaseModel):
    date: str
    label: str
    symbol: Optional[str] = None
    kind: str = "macro"


@app.post("/api/events")
def events_add(e: EventIn):
    from ..marketdata import events as ev
    try:
        return ev.add_user_event(e.date, e.label, e.symbol, e.kind)
    except ValueError as err:
        raise HTTPException(400, str(err))


@app.delete("/api/events/{event_id}")
def events_remove(event_id: str):
    from ..marketdata import events as ev
    ev.remove_user_event(event_id)
    return {"ok": True}


@app.get("/api/alerts")
def alerts_list(after: int = 0):
    return {"alerts": alerts.recent(after), "telegram": alerts.telegram_enabled()}


@app.post("/api/signals/scan")
def scan_now(bg: BackgroundTasks):
    bg.add_task(do_scan)
    return {"started": True}


@app.get("/api/analyze/{symbol}")
def analyze(symbol: str):
    sym = symbol.strip().upper()
    if not sym or len(sym) > 30 or not all(ch.isalnum() or ch in "&-_" for ch in sym):
        raise HTTPException(400, "invalid symbol")
    try:
        return _clean(engine.analyze(sym))
    except ValueError as e:
        raise HTTPException(404, str(e))
    except Exception as e:
        status = getattr(getattr(e, "response", None), "status_code", None)
        if status == 404:
            raise HTTPException(404, f"No price data for {sym}. Check the symbol (NSE code, e.g. FEDERALBNK).")
        log.exception("analyze %s failed", sym)
        raise HTTPException(502, f"could not analyze {sym}: {e}")


# ------------------------------------------------------------------ paper trades

def _spots(symbols: list[str]) -> dict[str, float]:
    """Latest underlying prices: a live quote when the broker gives one, else the last cached candle."""
    out: dict[str, float] = {}
    if symbols:
        try:
            out.update(engine.broker.quote(symbols))
        except Exception as e:
            log.info("quote failed (%s); using cached candles", e)
    for s in symbols:
        if s not in out:
            for interval in ("5m", "1d"):
                df = engine.candles(s, interval, refresh=False)
                if not df.empty:
                    out[s] = float(df["close"].iloc[-1])
                    break
    return out


def _option_ltp(t: dict) -> Optional[float]:
    chain = engine._chain(t["symbol"])
    if chain is None or str(chain.expiry) != t["expiry"]:
        return None
    q = next((q for q in chain.quotes if q.strike == t["strike"] and q.option_type == t["option_type"]), None)
    return q.ltp if q else None


def _marked(rows: list[dict]) -> list[dict]:
    open_syms = sorted({r["symbol"] for r in rows if r["status"] == "open"})
    spots = _spots(open_syms)
    now = now_ist().to_pydatetime().replace(tzinfo=None)
    return [paper.mark(r, spots.get(r["symbol"]), now,
                       _option_ltp(r) if r["status"] == "open" and r["instrument"] == "OPTION" else None)
            for r in rows]


@app.get("/api/paper")
def paper_list():
    marked = _marked(paper.PaperBook().rows())
    return _clean({"summary": paper.summary(marked),
                   "open": [t for t in marked if t["status"] == "open"],
                   "closed": [t for t in marked if t["status"] == "closed"]})


class PaperOpen(BaseModel):
    row: dict                       # a suggestion exactly as returned by /api/signals or /api/analyze
    lots: Optional[int] = None
    qty: Optional[int] = None       # for stock (non-F&O) trades
    entry_price: Optional[float] = None
    note: str = ""


@app.post("/api/paper")
def paper_open(req: PaperOpen):
    try:
        tid = paper.PaperBook().open_from_signal(req.row, req.lots, req.entry_price, req.qty, req.note)
    except (KeyError, ValueError) as e:
        raise HTTPException(400, f"cannot open paper trade: {e}")
    return {"id": tid}


class PaperExit(BaseModel):
    price: Optional[float] = None   # default: current price (live or model)


@app.post("/api/paper/{trade_id}/exit")
def paper_exit(trade_id: int, req: PaperExit):
    book = paper.PaperBook()
    t = book.get(trade_id)
    if not t or t["status"] != "open":
        raise HTTPException(404, "open trade not found")
    price = req.price
    if price is None:
        price = _marked([t])[0]["current_price"]
        if price is None:
            raise HTTPException(409, "no current price available; enter the exit price manually")
    book.close(trade_id, price, "manual")
    return {"ok": True, "exit_price": price}


@app.delete("/api/paper/{trade_id}")
def paper_delete(trade_id: int):
    paper.PaperBook().delete(trade_id)
    return {"ok": True}


# ------------------------------------------------------------------ discovered patterns

_pattern_run = {"running": False, "error": None, "started_at": None}


def _run_patterns():
    from ..research import discover
    _pattern_run.update(running=True, error=None, started_at=now_ist().isoformat())
    try:
        discover.run(source="yahoo" if engine.broker.name == "yahoo" else engine.broker.name)
    except Exception as e:
        log.exception("pattern discovery failed")
        _pattern_run["error"] = str(e)
    finally:
        _pattern_run["running"] = False


@app.get("/api/patterns")
def patterns(status: Optional[str] = None, group: Optional[str] = None, direction: Optional[int] = None,
             profile: Optional[str] = None, min_win: float = 0.0, min_n: int = 0, firing: bool = False,
             limit: int = 300):
    from ..research import discover
    data = discover.load("yahoo" if engine.broker.name == "yahoo" else engine.broker.name)
    if not data:
        return {"meta": None, "rules": [], "run": _pattern_run, "profiles": discover.PROFILES}
    rules = data["rules"]
    if status:
        wanted = set(status.split(","))
        rules = [r for r in rules if r["status"] in wanted]
    if group:
        rules = [r for r in rules if r["group"] == group]
    if direction in (1, -1):
        rules = [r for r in rules if r["direction"] == direction]
    if profile:
        rules = [r for r in rules if r["profile"] == profile]
    rules = [r for r in rules if (r["validation"]["win_rate"] or 0) >= min_win and r["validation"]["n"] >= min_n]
    if firing:
        rules = [r for r in rules if r["firing_now"]]
    meta = {k: v for k, v in data.items() if k != "rules"}
    meta["counts"] = {s: sum(r["status"] == s for r in data["rules"])
                      for s in ("validated", "promising", "insufficient data", "rejected")}
    return _clean({"meta": meta, "rules": rules[:limit], "total": len(rules), "run": _pattern_run,
                   "profiles": discover.PROFILES})


@app.post("/api/patterns/run")
def patterns_run():
    if _pattern_run["running"]:
        return {"started": False}
    threading.Thread(target=_run_patterns, name="pattern-discovery", daemon=True).start()
    return {"started": True}


@app.get("/api/strategies")
def strategies():
    out = []
    for s in ALL.values():
        trades, at = engine.cached_trades(s)
        rep = backtest.report(trades)
        out.append({"name": s.name, "style": s.style, "interval": s.interval, "description": s.description,
                    "computed_at": at, "overall": rep["overall"], "recent": rep["recent"],
                    "long": rep["long"], "short": rep["short"]})
    return _clean(out)


@app.get("/api/strategies/{name}")
def strategy_detail(name: str, symbol: Optional[str] = None):
    if name not in ALL:
        raise HTTPException(404, "unknown strategy")
    trades, at = engine.cached_trades(ALL[name])
    if symbol:
        trades = [t for t in trades if t.symbol == symbol]
    rep = backtest.report(trades)
    by_symbol = {}
    for t in trades:
        by_symbol.setdefault(t.symbol, []).append(t)
    rep["by_symbol"] = {k: backtest.stats(v) for k, v in sorted(by_symbol.items())}
    rep["trades"] = backtest.trade_dicts(sorted(trades, key=lambda t: t.entry_time, reverse=True)[:300])
    rep.update(name=name, description=ALL[name].description, style=ALL[name].style, computed_at=at)
    return _clean(rep)


class BacktestRequest(BaseModel):
    strategies: Optional[list[str]] = None
    symbols: Optional[list[str]] = None


@app.post("/api/backtests/run")
def run_backtests(req: BacktestRequest, bg: BackgroundTasks):
    if backtests_running():
        return {"started": False, "reason": "already running"}
    bad = [n for n in (req.strategies or []) if n not in ALL]
    if bad:
        raise HTTPException(400, f"unknown strategies: {bad}")
    bg.add_task(do_backtests, req.strategies, req.symbols)
    return {"started": True}


@app.get("/api/chart/{symbol}")
def chart(symbol: str, interval: str = "1d"):
    if interval not in ("5m", "15m", "1d"):
        raise HTTPException(400, "interval must be 5m, 15m or 1d")
    df = engine.candles(symbol, interval, refresh=False)
    if df.empty:
        df = engine.candles(symbol, interval, refresh=True)
    df = df.tail(400 if interval == "1d" else 75 * 5)
    c = df["close"]
    lines = {"ema20": ind.ema(c, 20), "ema50": ind.ema(c, 50)}
    if interval != "1d":
        lines["vwap"] = ind.vwap(df)
    else:
        bb = ind.bollinger(c)
        lines["bb_upper"], lines["bb_lower"] = bb["upper"], bb["lower"]
    ts = [int(t.timestamp()) + 19800 for t in df.index]  # shift so the chart shows IST wall-clock time
    candles = [{"time": t, "open": r.open, "high": r.high, "low": r.low, "close": r.close}
               for t, r in zip(ts, df.itertuples())]
    overlays = {k: [{"time": t, "value": float(v)} for t, v in zip(ts, s) if pd.notna(v)] for k, s in lines.items()}
    return _clean({"symbol": symbol, "interval": interval, "candles": candles, "overlays": overlays})


def _credentials_present() -> dict:
    """Which data sources have credentials in .env (names only, never values)."""
    load_env()
    has = lambda *ks: all(os.getenv(k) for k in ks)
    common = has("MSTOCK_USERNAME", "MSTOCK_PASSWORD")
    return {
        "yahoo": True,
        "mstock_a": common and bool(os.getenv("MSTOCK_TYPEA_API_KEY") or os.getenv("MSTOCK_API_KEY")),
        "mstock_b": common and bool(os.getenv("MSTOCK_TYPEB_API_KEY")),
        "totp_secret": bool(os.getenv("MSTOCK_TOTP_SECRET")),
    }


@app.get("/api/settings")
def get_settings():
    return {**load_settings(), "sources": SOURCES, "credentials": _credentials_present(),
            "active_source": engine.broker.name}


@app.put("/api/settings")
def put_settings(body: dict, bg: BackgroundTasks):
    new_source = body.get("data_source")
    if new_source and new_source != engine.broker.name:
        if new_source not in SOURCES:
            raise HTTPException(400, f"unknown data source {new_source}")
        try:
            broker = get_broker(new_source)
        except Exception as e:
            raise HTTPException(400, f"cannot use {SOURCES[new_source]}: {e}")
        engine.set_broker(broker)
        _state["source_error"] = None
        _state["error"] = None
        _state["signals"] = []
    saved = save_settings(body)
    bg.add_task(_refresh_after_settings)
    return saved


def _refresh_after_settings():
    try:
        start_backtests()
    except Exception:
        log.exception("backtests after settings change failed")
    do_scan()


_catalog_cache: dict = {"at": 0.0, "rows": None}


@app.get("/api/optionchain")
def optionchain_status():
    return _clean(optionchain.coverage())


@app.post("/api/optionchain/update")
def optionchain_update():
    return {"started": start_optionchain_update()}


@app.get("/api/universe/categories")
def universe_categories():
    import time as _t
    if _catalog_cache["rows"] is None or _t.time() - _catalog_cache["at"] > 3600:
        _catalog_cache["rows"] = categories.catalog()
        _catalog_cache["at"] = _t.time()
    return {"categories": _catalog_cache["rows"], "indices": list(universe.INDICES)}


@app.get("/api/universe/search")
def universe_search(q: str, limit: int = 12, fno_only: bool = False):
    return {"results": categories.search(q, min(limit, 50), fno_only)}


@app.post("/api/universe/preview")
def universe_preview(body: dict):
    wl = resolve_watchlist(body)
    lots = universe.nse_lots()
    return {"count": len(wl), "symbols": [{"symbol": s, "lot_size": lots.get(s)} for s in wl]}


@app.get("/api/journal")
def journal():
    j = Journal()
    return _clean({"summary": j.summary(), "rows": j.rows(300)})


class TakenRequest(BaseModel):
    id: str
    taken: bool
    note: str = ""


class TrackRequest(BaseModel):
    row: dict
    note: str = ""


@app.post("/api/journal/track")
def journal_track(req: TrackRequest):
    """Add one suggestion to the user's journal (its outcome is then tracked automatically)."""
    if "id" not in req.row or "signal" not in req.row:
        raise HTTPException(400, "not a suggestion")
    j = Journal()
    j.record([req.row])
    if req.note:
        j.mark_taken(req.row["id"], False, req.note)
    return {"ok": True}


class JournalId(BaseModel):
    id: str


@app.post("/api/journal/remove")
def journal_remove(req: JournalId):
    Journal().remove(req.id)
    return {"ok": True}


@app.get("/api/forward-test")
def forward_test():
    """Aggregate live accuracy of every scan suggestion vs its stated confidence (no row listing)."""
    rows = [r for r in Journal(table="forward").rows(20000) if r["outcome_r"] is not None]
    buckets = []
    for lo, hi in ((0, 0.4), (0.4, 0.5), (0.5, 0.6), (0.6, 0.7), (0.7, 0.8), (0.8, 1.01)):
        b = [r for r in rows if lo <= r["confidence"] < hi]
        if b:
            buckets.append({"range": f"{int(lo*100)}-{min(100, int(hi*100))}%", "n": len(b),
                            "stated": round(sum(r["confidence"] for r in b) / len(b), 3),
                            "actual_win_rate": round(sum(r["outcome_r"] > 0 for r in b) / len(b), 3),
                            "avg_r": round(sum(r["outcome_r"] for r in b) / len(b), 3)})
    return {"summary": Journal(table="forward").summary(), "by_confidence": buckets}


@app.post("/api/journal/taken")
def journal_taken(req: TakenRequest):
    Journal().mark_taken(req.id, req.taken, req.note)
    return {"ok": True}


# Serve the built React app (web/dist) when present, so one process serves everything.
_dist = Path(__file__).resolve().parents[2] / "web" / "dist"
if _dist.exists():
    app.mount("/assets", StaticFiles(directory=_dist / "assets"), name="assets")

    @app.get("/{path:path}", include_in_schema=False)
    def spa(path: str):
        """Serve real files from web/dist; any other non-API path gets index.html so the React router
        can handle it (e.g. refreshing /settings)."""
        if path.startswith("api/"):
            raise HTTPException(404, "Not Found")
        file = (_dist / path).resolve()
        if path and file.is_file() and _dist.resolve() in file.parents:
            return FileResponse(file)
        return FileResponse(_dist / "index.html")
