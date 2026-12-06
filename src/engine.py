"""Orchestration: data -> strategies -> backtest stats -> live signals with confidence -> option trades -> journal."""
from __future__ import annotations

import json
import logging
import os
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Optional

import pandas as pd

from . import backtest, scoring
from .backtest import Trade
from .brokers.base import IST, BrokerClient, NotSupported
from .marketdata import universe
from .marketdata.store import CandleStore, drop_incomplete_bar, now_ist
from . import features as feat_mod
from . import gates
from .options import structure
from .research import verdicts
from .options.mapper import map_signal
from .scoring.model import ConfidenceModel
from .strategies import ALL, Signal, Strategy, add_regime

log = logging.getLogger(__name__)
DATA = Path(__file__).resolve().parents[1] / "data"
BT_DIR = DATA / "backtests"
MODEL_DIR = DATA / "models"
BT_VERSION = 3  # bump when trade records change shape or coverage (v3: full daily history, proven setups)
BACKTEST_DAILY_DAYS = 365 * 20
SETTINGS_FILE = DATA / "settings.json"
JOURNAL_DB = DATA / "journal.db"

DEFAULT_SETTINGS = {
    "capital": 200000.0,
    "risk_pct": 0.01,
    "allow_0dte": False,
    "min_confidence": 0.0,
    "data_source": "yahoo",            # "yahoo" | "mstock_a" | "mstock_b"
    "indices": ["NIFTY", "BANKNIFTY", "FINNIFTY", "SENSEX"],
    "categories": ["NIFTY50"],         # category keys from marketdata.categories
    "category_mode": "all",            # "any" = union of categories, "all" = stocks in every selected category
    "fno_only": True,                  # only stocks with options (required for option trades)
    "extra_symbols": [],               # always included, e.g. ["RELIANCE"]
    "excluded_symbols": [],
    "conf_high": 0.80,                 # confidence at or above this = High
    "conf_medium": 0.60,               # at or above this (and below High) = Medium; below = Low
    "max_vix_for_buying": None,        # e.g. 22: flag option buying when India VIX is above this
    # portfolio risk limits (see src/risk.py)
    "max_open_positions": 5,
    "max_total_risk_pct": 0.05,
    "max_per_sector": 2,
    "max_new_per_day": 3,
    "daily_loss_limit_pct": 0.03,
    # alerts (see src/alerts.py)
    "alerts_enabled": True,
    "include_broker_positions": False,  # count real mStock positions in the risk limits
    "alert_min_confidence": 0.60,
}
LEGACY_KEYS = {"watchlist"}


def load_settings() -> dict:
    s = dict(DEFAULT_SETTINGS)
    if SETTINGS_FILE.exists():
        saved = json.loads(SETTINGS_FILE.read_text())
        if "watchlist" in saved and "categories" not in saved:  # migrate the old flat watchlist
            saved["indices"] = [x for x in saved["watchlist"] if x in universe.INDICES]
            saved["extra_symbols"] = [x for x in saved["watchlist"] if x not in universe.INDICES]
            saved["categories"] = []
        s.update({k: v for k, v in saved.items() if k not in LEGACY_KEYS})
    s["watchlist"] = resolve_watchlist(s)
    return s


def grade(p: float, settings: dict, symbol_trades: int) -> str:
    if p >= settings.get("conf_high", 0.8):
        return "High"
    if p >= settings.get("conf_medium", 0.6):
        return "Medium"
    return "Low"


def resolve_watchlist(s: dict) -> list[str]:
    """Indices + stocks from the selected categories + extra symbols, minus exclusions."""
    from .marketdata import categories
    stocks = categories.resolve_stocks(s.get("categories", []), s.get("category_mode", "any"), s.get("fno_only", True))
    seen, out = set(), []
    excluded = {x.upper() for x in s.get("excluded_symbols", [])}
    for sym in [*s.get("indices", []), *stocks, *s.get("extra_symbols", [])]:
        sym = sym.upper()
        if sym not in seen and sym not in excluded:
            seen.add(sym)
            out.append(sym)
    return out


def save_settings(new: dict) -> dict:
    s = load_settings()
    s.update({k: v for k, v in new.items() if k in DEFAULT_SETTINGS})
    s.pop("watchlist", None)
    DATA.mkdir(parents=True, exist_ok=True)
    SETTINGS_FILE.write_text(json.dumps(s, indent=2))
    return load_settings()


# ------------------------------------------------------------------ live status of a signal

def live_status(df: pd.DataFrame, sig: Signal) -> str:
    """pending (trigger not hit yet), triggered, invalidated or expired, judged from bars after the signal."""
    after = df.iloc[sig.bar_index + 1:]
    if sig.style == "intraday":
        after = after[after.index.date == sig.bar_time.date()]
    if sig.entry_type == "market":
        return "triggered" if len(after) else "pending"
    for k, (_, row) in enumerate(after.iterrows()):
        if k >= sig.valid_bars:
            return "expired"
        if sig.direction == 1:
            if row["low"] <= sig.stop and row["high"] < sig.entry:
                return "invalidated"
            if row["high"] >= sig.entry:
                return "triggered"
        else:
            if row["high"] >= sig.stop and row["low"] > sig.entry:
                return "invalidated"
            if row["low"] <= sig.entry:
                return "triggered"
    return "pending" if len(after) < sig.valid_bars else "expired"


@dataclass
class Engine:
    broker: BrokerClient
    store: CandleStore = field(init=False)
    _vix: Optional[pd.Series] = field(default=None, init=False)
    _chain_client: Optional[object] = field(default=None, init=False)
    _chain_client_tried: bool = field(default=False, init=False)

    def __post_init__(self):
        self.store = CandleStore(self.broker)

    def set_broker(self, broker: BrokerClient) -> None:
        self.broker = broker
        self._chain_client, self._chain_client_tried = None, False
        self.store = CandleStore(broker)
        self._vix = None

    def ensure_session(self) -> None:
        """Log in to the broker once, up front. Raises if that fails, so callers abort the whole run
        instead of every symbol (and thread) attempting its own login."""
        if getattr(self.broker, "logged_in", True):
            return
        self.broker.login()

    @property
    def bt_dir(self) -> Path:
        return BT_DIR / self.broker.name

    # ---------------- data
    def candles(self, symbol: str, interval: str, refresh: bool = True, days: Optional[int] = None) -> pd.DataFrame:
        return self.store.get(symbol, interval, days=days, refresh=refresh)

    def vix(self, refresh: bool = True) -> pd.Series:
        if self._vix is None or refresh:
            try:
                self._vix = self.store.get("INDIAVIX", "1d", refresh=refresh)["close"]
            except Exception as e:  # VIX is an input to the regime, not essential
                log.warning("VIX unavailable: %s", e)
                self._vix = pd.Series(dtype=float)
        return self._vix

    # ---------------- backtests
    def run_backtests(self, symbols: list[str], refresh_data: bool = True) -> dict[str, list[Trade]]:
        """Backtest every strategy on every symbol. Each symbol's candles are fetched once (in parallel)
        and shared by all strategies; trades are tagged with entry features; then the confidence
        models are retrained."""
        if refresh_data:
            self.ensure_session()
        vix = self.vix(refresh_data)
        failures: list[str] = []
        strategies = list(ALL.values())

        def one(sym: str) -> dict[str, list[Trade]]:
            try:
                # Backtests use all daily history on disk (more trades behind each confidence figure);
                # live scans keep the recent window for speed.
                frames = {"1d": drop_incomplete_bar(self.candles(sym, "1d", refresh=refresh_data, days=BACKTEST_DAILY_DAYS), "1d"),
                          "5m": drop_incomplete_bar(self.candles(sym, "5m", refresh=refresh_data), "5m")}
                return backtest.run_all(strategies, frames, sym, universe.get(sym).kind, vix)
            except Exception as e:
                log.warning("backtest %s failed: %s", sym, e)
                failures.append(sym)
                return {}

        workers = 4 if self.broker.name.startswith("mstock") else 12
        with ThreadPoolExecutor(max_workers=workers) as ex:
            per_symbol = list(ex.map(one, symbols))
        if symbols and len(failures) == len(symbols):
            # Data source unavailable (e.g. broker not logged in): keep the previous results.
            log.warning("backtests: no data for any symbol, keeping cached results")
            return {s.name: self.cached_trades(s)[0] for s in strategies}

        by_strat: dict[str, list[Trade]] = {s.name: [] for s in strategies}
        for res in per_symbol:
            for name, trades in res.items():
                by_strat[name].extend(trades)
        self.bt_dir.mkdir(parents=True, exist_ok=True)
        stamp = now_ist().isoformat()
        for name, trades in by_strat.items():
            (self.bt_dir / f"{name}.json").write_text(json.dumps({
                "strategy": name, "computed_at": stamp, "symbols": symbols, "version": BT_VERSION,
                "trades": backtest.trade_dicts(trades),
            }))
        self.train_models(by_strat)
        return by_strat

    def backtest(self, strategy: Strategy, symbols: list[str], refresh_data: bool = True) -> list[Trade]:
        """Kept for callers that ask for one strategy; strategies share data, so all are rerun."""
        return self.run_backtests(symbols, refresh_data).get(strategy.name, [])

    def cached_trades(self, strategy: Strategy) -> tuple[list[Trade], Optional[str]]:
        p = self.bt_dir / f"{strategy.name}.json"
        if not p.exists():
            return [], None
        raw = json.loads(p.read_text())
        trades = [Trade(**{k: v for k, v in t.items() if k != "win"}) for t in raw["trades"]]
        return trades, raw["computed_at"] if raw.get("version") == BT_VERSION else None

    def ensure_backtests(self, symbols: list[str], max_age_hours: float = 20) -> None:
        self.ensure_session()
        stale = False
        for strat in ALL.values():
            _, at = self.cached_trades(strat)
            if at is None or (now_ist() - pd.Timestamp(at)).total_seconds() > max_age_hours * 3600:
                stale = True
                break
        if stale:
            log.info("running backtests for %d symbols", len(symbols))
            self.run_backtests(symbols)
        elif not all(self.model(st) for st in ("intraday", "positional")):
            self.train_models({s.name: self.cached_trades(s)[0] for s in ALL.values()})

    # ---------------- confidence models
    @property
    def model_dir(self) -> Path:
        return MODEL_DIR / self.broker.name

    def train_models(self, by_strat: dict[str, list[Trade]]) -> dict[str, Optional[ConfidenceModel]]:
        out = {}
        self.model_dir.mkdir(parents=True, exist_ok=True)
        for style in ("intraday", "positional"):
            trades = [t for name, ts in by_strat.items() if ALL[name].style == style for t in ts]
            m = ConfidenceModel.train(trades, style)
            path = self.model_dir / f"{style}.json"
            if m is None:
                path.unlink(missing_ok=True)
                log.info("confidence model %s: not enough trades (%d)", style, len(trades))
            else:
                path.write_text(json.dumps(m.to_dict()))
                log.info("confidence model %s: n=%d auc=%.3f skill=%.3f usable=%s", style, m.n_train,
                         m.metrics["auc"], m.metrics["brier_skill"], m.usable)
            out[style] = m
        self._models = {}
        return out

    def model(self, style: str) -> Optional[ConfidenceModel]:
        cache = getattr(self, "_models", None)
        if cache is None:
            cache = self._models = {}
        key = (self.broker.name, style)
        if key not in cache:
            path = self.model_dir / f"{style}.json"
            cache[key] = ConfidenceModel.from_dict(json.loads(path.read_text())) if path.exists() else None
        return cache[key]

    def confidence(self, sig: Signal, feats: dict, pool: list[Trade], settings: dict) -> dict:
        """Model-based confidence when the model proved itself out of sample; else historical rates."""
        hist = scoring.estimate(pool, sig.symbol, sig.regime, sig.direction)
        out = hist.to_dict()
        m = self.model(sig.style)
        if m is not None and m.usable:
            pred = m.predict(sig.strategy, feats)
            out.update(probability=round(pred["probability"], 3), percent=round(100 * pred["probability"]),
                       expectancy_r=round(pred["expectancy_r"], 3), drivers=pred["drivers"], method="model",
                       model={"auc": m.metrics["auc"], "brier_skill": m.metrics["brier_skill"], "n": m.n_train})
        else:
            out.update(method="historical", drivers=[],
                       model=None if m is None else {"auc": m.metrics["auc"], "brier_skill": m.metrics["brier_skill"],
                                                     "n": m.n_train, "rejected": True})
        out["historical_probability"] = round(hist.probability, 3)
        out["grade"] = grade(out["probability"], settings, out["symbol_trades"])
        out["features"] = feats
        return out

    # ---------------- live scan
    def _frames(self, sym: str, intraday: bool = True) -> dict[str, pd.DataFrame]:
        frames = {"1d": drop_incomplete_bar(self.candles(sym, "1d"), "1d")}
        if intraday:
            try:
                frames["5m"] = drop_incomplete_bar(self.candles(sym, "5m"), "5m")
            except Exception as e:  # daily-only symbols still get positional analysis
                log.info("5m data for %s unavailable: %s", sym, e)
        return frames

    def _live_chain_client(self):
        """mStock Type B as the live option-chain / account source when the data source is not Type B itself.
        Its login is single-flight with a cooldown/hard block on failure, so this cannot hammer the account."""
        if not self._chain_client_tried:
            self._chain_client_tried = True
            if os.getenv("MSTOCK_TYPEB_API_KEY") and self.broker.name != "mstock_b":
                try:
                    from .brokers.mstock import make_client
                    self._chain_client = make_client("B")
                except Exception as e:
                    log.info("mStock chain source unavailable: %s", e)
        return self._chain_client

    def _chain(self, sym: str):
        for src in (self.broker, self._live_chain_client()):
            if src is None:
                continue
            try:
                return src.option_chain(sym)
            except (NotSupported, NotImplementedError, AttributeError):
                continue
            except Exception as e:
                log.info("option chain for %s from %s unavailable: %s", sym, getattr(src, "name", src), e)
                return None
        return None

    def _symbol_signals(self, sym: str, frames: dict[str, pd.DataFrame], strategies: list[Strategy],
                        trades_by_strat: dict[str, list[Trade]], settings: dict, vix_series: pd.Series,
                        now: pd.Timestamp, min_confidence: float) -> list[dict]:
        """Live setups for one symbol: signals on the latest closed bars, scored and mapped to options."""
        daily = frames["1d"]
        if daily.empty:
            return []
        live = frames.get("5m")
        spot = float((live if live is not None and len(live) else daily)["close"].iloc[-1])
        vix_now = float(vix_series.iloc[-1]) if len(vix_series) else None
        chain, chain_tried = None, False
        u = universe.get(sym)
        has_options = u.kind == "INDEX" or bool(u.lot_size)
        out: list[dict] = []
        by_interval: dict[str, list[Strategy]] = {}
        for strat in strategies:
            by_interval.setdefault(strat.interval, []).append(strat)
        for interval, strats in by_interval.items():
            df = frames.get(interval)
            if df is None or df.empty:
                continue
            data = add_regime(df, vix_series)
            ff = feat_mod.frame_features(data, daily if interval != "1d" else None, vix_series)
            sigs = {st.name: (st.generate(data, sym) if len(data) >= st.min_bars else []) for st in strats}
            conf_counts = feat_mod.confluence_counts(sigs)
            n = len(data)
            for strat in strats:
                for sig in sigs[strat.name]:
                    if sig.bar_index < n - 1 - sig.valid_bars:
                        continue
                    if sig.style == "intraday" and sig.bar_time.date() != now.date():
                        continue
                    status = live_status(data, sig)
                    if status in ("invalidated", "expired"):
                        continue
                    feats = feat_mod.signal_features(ff, sig.bar_index, sig.direction, sig.risk, sig.style,
                                                     conf_counts.get((strat.name, sig.bar_index), 0))
                    conf = self.confidence(sig, feats, trades_by_strat.get(strat.name, []), settings)
                    if conf["probability"] < min_confidence:
                        continue
                    if has_options:
                        if not chain_tried:
                            chain, chain_tried = self._chain(sym), True
                        opt = map_signal(sig, spot, daily["close"], vix_now, now.to_pydatetime(),
                                         settings["capital"], settings["risk_pct"], chain=chain,
                                         allow_0dte=settings["allow_0dte"]).to_dict()
                        try:
                            opt = structure.enhance(opt, sig, now.to_pydatetime())
                        except Exception as e:  # structure/liquidity are advisory; never drop the suggestion
                            log.info("structure check for %s failed: %s", sym, e)
                    else:
                        opt = None  # no F&O on this stock: only the underlying levels apply
                    checks = [g for g in (gates.regime_gate(strat.name, sig.regime, trades_by_strat.get(strat.name, [])),
                                          gates.vix_gate(vix_now, settings.get("max_vix_for_buying")),
                                          verdicts.verdict(strat.name, sym, u.kind == "INDEX") if has_options else None) if g]
                    try:
                        checks += gates.event_gates(sym, now.date(), sig.max_hold_bars if sig.style == "positional" else 1,
                                                    opt["expiry"] if opt else None)
                    except Exception as e:
                        log.info("event check for %s failed: %s", sym, e)
                    out.append({
                        "id": f"{sig.strategy}|{sym}|{sig.bar_time.isoformat()}|{sig.direction}",
                        "status": status, "spot": spot, "generated_at": now.isoformat(),
                        "signal": sig.to_dict(), "strategy_description": strat.description,
                        "confidence": conf, "option": opt, "checks": checks,
                        "blocked": any(c["level"] == "block" for c in checks),
                        "rank_score": round(conf["probability"] * max(conf["expectancy_r"], 0.0), 4),
                    })
        return out

    @staticmethod
    def _finalise(results: list[dict]) -> list[dict]:
        """Newest signal per symbol+strategy+direction, confluence tags, ranked."""
        latest: dict[tuple, dict] = {}
        for r in results:
            k = (r["signal"]["symbol"], r["signal"]["strategy"], r["signal"]["direction"])
            if k not in latest or r["signal"]["bar_time"] > latest[k]["signal"]["bar_time"]:
                latest[k] = r
        results = list(latest.values())
        for r in results:
            same = {x["signal"]["strategy"] for x in results
                    if x["signal"]["symbol"] == r["signal"]["symbol"] and x["signal"]["direction"] == r["signal"]["direction"]
                    and x["signal"]["style"] == r["signal"]["style"]}
            r["confluence"] = sorted(same - {r["signal"]["strategy"]})
        results.sort(key=lambda r: (not r.get("blocked"), r["rank_score"], r["confidence"]["probability"]), reverse=True)
        return results

    def scan(self, symbols: Optional[list[str]] = None, styles: tuple[str, ...] = ("intraday", "positional")) -> list[dict]:
        self.ensure_session()
        settings = load_settings()
        symbols = symbols or settings["watchlist"]
        vix_series = self.vix()
        now = now_ist()
        strategies = [s for s in ALL.values() if s.style in styles]
        trades_by_strat = {s.name: self.cached_trades(s)[0] for s in strategies}

        def one(sym: str) -> list[dict]:
            try:
                frames = self._frames(sym, "intraday" in styles)
            except Exception as e:
                log.warning("data for %s failed: %s", sym, e)
                return []
            return self._symbol_signals(sym, frames, strategies, trades_by_strat, settings, vix_series, now,
                                        settings["min_confidence"])

        # Network-bound, so threads help; broker clients throttle themselves where the API requires it.
        workers = 4 if self.broker.name.startswith("mstock") else 12
        with ThreadPoolExecutor(max_workers=workers) as ex:
            results = [r for rows in ex.map(one, symbols) for r in rows]
        results = self._finalise(results)
        Journal(table="forward").record(results)  # background forward-test log, not the user's journal
        return results

    # ---------------- ad-hoc analysis of one symbol
    def analyze(self, symbol: str) -> dict:
        """Everything about one symbol, whether or not it is in the watchlist: indicator snapshot,
        live setups, and how each strategy has done on this symbol historically. Not journaled,
        so ad-hoc lookups don't distort the live-accuracy record."""
        from . import indicators as ind
        from .options.mapper import historical_vol
        self.ensure_session()
        sym = symbol.upper().strip()
        settings = load_settings()
        frames = self._frames(sym)
        daily = frames["1d"]
        if daily.empty:
            raise ValueError(f"No price data for {sym}")
        vix_series = self._vix if self._vix is not None else self.vix()
        u = universe.get(sym)
        now = now_ist()

        # Backtest every strategy on this symbol now, and include it in the confidence pool.
        per_strategy, trades_by_strat = [], {}
        own_all = backtest.run_all(list(ALL.values()), frames, sym, u.kind, vix_series)
        for strat in ALL.values():
            own = own_all.get(strat.name, [])
            trades_by_strat[strat.name] = [t for t in self.cached_trades(strat)[0] if t.symbol != sym] + own
            rep = backtest.report(own)
            per_strategy.append({
                "name": strat.name, "style": strat.style, "description": strat.description,
                "overall": rep["overall"], "recent": rep["recent"], "long": rep["long"], "short": rep["short"],
                "last_trades": backtest.trade_dicts(sorted(own, key=lambda t: t.entry_time)[-5:]),
            })

        setups = self._finalise(self._symbol_signals(sym, frames, list(ALL.values()), trades_by_strat, settings,
                                                     vix_series, now, 0.0))

        c = daily["close"]
        e20, e50, e200 = ind.ema(c, 20), ind.ema(c, 50), ind.ema(c, 200)
        atr = ind.atr(daily)
        reg = add_regime(daily, vix_series)
        last = float(c.iloc[-1])
        live = frames.get("5m")
        spot = float(live["close"].iloc[-1]) if live is not None and len(live) else last
        hi52, lo52 = float(daily["high"].tail(252).max()), float(daily["low"].tail(252).min())
        snapshot = {
            "symbol": sym, "kind": u.kind, "spot": spot, "last_close": last,
            "last_close_date": daily.index[-1].date().isoformat(),
            "change_1d_pct": float(c.pct_change().iloc[-1] * 100) if len(c) > 1 else None,
            "change_5d_pct": float((c.iloc[-1] / c.iloc[-6] - 1) * 100) if len(c) > 6 else None,
            "change_1m_pct": float((c.iloc[-1] / c.iloc[-22] - 1) * 100) if len(c) > 22 else None,
            "trend": str(reg["trend"].iloc[-1]), "regime": str(reg["regime"].iloc[-1]),
            "rsi14": float(ind.rsi(c).iloc[-1]), "adx14": float(ind.adx(daily)["adx"].iloc[-1]),
            "atr14": float(atr.iloc[-1]), "atr_pct": float(atr.iloc[-1] / last * 100),
            "ema20": float(e20.iloc[-1]), "ema50": float(e50.iloc[-1]),
            "ema200": float(e200.iloc[-1]) if len(c) >= 200 else None,
            "high_52w": hi52, "low_52w": lo52,
            "from_52w_high_pct": (last / hi52 - 1) * 100, "from_52w_low_pct": (last / lo52 - 1) * 100,
            "hv20_pct": historical_vol(c) * 100,
            "india_vix": float(vix_series.iloc[-1]) if len(vix_series) else None,
            "fno": bool(u.lot_size) or u.kind == "INDEX", "lot_size": u.lot_size or None,
            "in_watchlist": sym in settings["watchlist"],
        }
        return {"snapshot": snapshot, "setups": setups, "strategies": per_strategy, "analyzed_at": now.isoformat()}


# ------------------------------------------------------------------ journal

class Journal:
    """Suggestions with outcomes filled in from later candles.

    table="signals": the user's journal: only suggestions they chose to track.
    table="forward": automatic forward-test log of every scan result, used only for aggregate
                     "does live accuracy match the stated confidence" statistics, never listed row by row.
    """

    TABLES = ("signals", "forward")

    def __init__(self, path: Path = JOURNAL_DB, table: str = "signals"):
        if table not in self.TABLES:
            raise ValueError(table)
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path = path
        self.table = table
        with self._conn() as c:
            for t in self.TABLES:
                c.execute(f"""CREATE TABLE IF NOT EXISTS {t}(
                    id TEXT PRIMARY KEY, created_at TEXT, symbol TEXT, strategy TEXT, style TEXT,
                    direction INTEGER, confidence REAL, payload TEXT,
                    outcome TEXT, outcome_r REAL, closed_at TEXT, taken INTEGER DEFAULT 0, note TEXT)""")
            c.execute("CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT)")
            # One-time migration: earlier versions put every scan result in the journal. Keep only the
            # entries the user marked as taken; move the rest to the forward-test log.
            if not c.execute("SELECT 1 FROM meta WHERE key='journal_v2'").fetchone():
                c.execute("INSERT OR IGNORE INTO forward SELECT * FROM signals WHERE taken = 0")
                c.execute("DELETE FROM signals WHERE taken = 0")
                c.execute("INSERT INTO meta VALUES ('journal_v2', '1')")

    def _conn(self):
        return sqlite3.connect(self.path)

    def record(self, results: list[dict]) -> None:
        with self._conn() as c:
            for r in results:
                s = r["signal"]
                c.execute(f"""INSERT OR IGNORE INTO {self.table}(id, created_at, symbol, strategy, style, direction, confidence, payload)
                             VALUES (?,?,?,?,?,?,?,?)""",
                          (r["id"], r["generated_at"], s["symbol"], s["strategy"], s["style"], s["direction"],
                           r["confidence"]["probability"], json.dumps(r)))

    def mark_taken(self, sig_id: str, taken: bool, note: str = "") -> None:
        with self._conn() as c:
            c.execute(f"UPDATE {self.table} SET taken=?, note=? WHERE id=?", (int(taken), note, sig_id))

    def remove(self, sig_id: str) -> None:
        with self._conn() as c:
            c.execute(f"DELETE FROM {self.table} WHERE id=?", (sig_id,))

    def rows(self, limit: int = 500) -> list[dict]:
        with self._conn() as c:
            c.row_factory = sqlite3.Row
            rows = c.execute(f"SELECT * FROM {self.table} ORDER BY created_at DESC LIMIT ?", (limit,)).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["payload"] = json.loads(d["payload"])
            out.append(d)
        return out

    def update_outcomes(self, engine: Engine) -> int:
        """Replay each open suggestion against candles that arrived after it."""
        updated = 0
        with self._conn() as c:
            open_rows = c.execute(f"SELECT id, payload FROM {self.table} WHERE outcome IS NULL").fetchall()
        for sig_id, payload in open_rows:
            r = json.loads(payload)
            s = r["signal"]
            try:
                df = engine.candles(s["symbol"], s["interval"], refresh=False)
            except Exception:
                continue
            bar_time = pd.Timestamp(s["bar_time"])
            if bar_time not in df.index:
                continue
            i = df.index.get_loc(bar_time)
            sig = Signal(**{k: s[k] for k in Signal.__dataclass_fields__ if k not in ("bar_time", "bar_index")},
                         bar_time=bar_time, bar_index=i)
            t = backtest.simulate(df, sig, backtest.COST_FRACTION.get(universe.get(s["symbol"]).kind, 0.0006))
            outcome = None
            if t is not None:
                outcome, r_val, closed = t.exit_reason, t.r, t.exit_time
            elif live_status(df, sig) in ("invalidated", "expired"):
                outcome, r_val, closed = "not_triggered", None, now_ist().isoformat()
            if outcome:
                with self._conn() as c:
                    c.execute(f"UPDATE {self.table} SET outcome=?, outcome_r=?, closed_at=? WHERE id=?",
                              (outcome, r_val, closed, sig_id))
                updated += 1
        return updated

    def summary(self) -> dict:
        rows = [r for r in self.rows(5000) if r["outcome_r"] is not None]
        if not rows:
            return {"closed": 0}
        rs = [r["outcome_r"] for r in rows]
        exp = sum(r["confidence"] for r in rows) / len(rows)
        return {
            "closed": len(rows),
            "win_rate": sum(x > 0 for x in rs) / len(rs),
            "avg_confidence": exp,
            "avg_r": sum(rs) / len(rs),
            "taken": sum(r["taken"] for r in rows),
        }
