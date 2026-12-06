import math
from datetime import datetime

import numpy as np
import pandas as pd
import pytest

from src import backtest, indicators as ind, scoring
from src.backtest import Trade
from src.options import greeks, implied_vol, price
from src.options.mapper import map_signal, upcoming_expiries
from src.marketdata import universe
from src.strategies import ALL, add_regime
from src.strategies.base import Signal

IST = "Asia/Kolkata"


def daily(closes, spread=1.0):
    idx = pd.date_range("2024-01-01", periods=len(closes), freq="B", tz=IST)
    c = np.asarray(closes, dtype=float)
    o = np.r_[c[0], c[:-1]]
    return pd.DataFrame({"open": o, "high": np.maximum(o, c) + spread, "low": np.minimum(o, c) - spread,
                         "close": c, "volume": 1000.0}, index=idx)


def sig(df, i, direction=1, entry=None, stop=None, **kw):
    entry = entry if entry is not None else df["close"].iloc[i]
    return Signal(strategy="t", symbol="NIFTY", style=kw.pop("style", "positional"), interval="1d",
                  direction=direction, bar_time=df.index[i], bar_index=i, entry=entry,
                  stop=stop if stop is not None else entry - direction * 10, **kw)


# ---------------------------------------------------------------- indicators

def test_rsi_extremes():
    assert ind.rsi(pd.Series(np.arange(1, 40, dtype=float))).iloc[-1] == 100
    assert ind.rsi(pd.Series(np.arange(40, 1, -1, dtype=float))).iloc[-1] == pytest.approx(0)


def test_sma_ema_reference():
    s = pd.Series([1, 2, 3, 4, 5], dtype=float)
    assert ind.sma(s, 3).iloc[-1] == 4
    assert ind.ema(s, 3).iloc[-1] == pytest.approx(4.0625)  # alpha=0.5 recursive from 1


def test_atr_constant_range():
    df = daily([100] * 30, spread=2)
    assert ind.atr(df, 14).iloc[-1] == pytest.approx(4)


def test_indicators_are_causal():
    """Appending future bars must not change any indicator value on earlier bars."""
    rng = np.random.default_rng(1)
    df = daily(100 + rng.normal(0, 1, 300).cumsum())
    short = df.iloc[:200]
    for f in (lambda d: ind.rsi(d["close"]), lambda d: ind.macd(d["close"])["hist"], lambda d: ind.atr(d),
              lambda d: ind.adx(d)["adx"], lambda d: ind.supertrend(d)["supertrend"],
              lambda d: ind.bollinger(d["close"])["upper"], lambda d: ind.donchian(d)["upper"]):
        pd.testing.assert_series_equal(f(short), f(df).iloc[:200], check_names=False)


def test_signals_are_causal():
    rng = np.random.default_rng(7)
    df = daily(1000 + rng.normal(0, 8, 600).cumsum(), spread=5)
    for name in ("ema_pullback", "bb_squeeze_breakout", "donchian_breakout", "rsi2_reversion"):
        s = ALL[name]
        full = {(x.bar_time, x.direction, round(x.entry, 6)) for x in s.generate(add_regime(df), "X")}
        part = {(x.bar_time, x.direction, round(x.entry, 6)) for x in s.generate(add_regime(df.iloc[:400]), "X")}
        assert part == {k for k in full if k[0] <= df.index[399]}, name


# ---------------------------------------------------------------- backtester

def test_long_hits_t2():
    df = daily([100, 100, 100] + list(range(101, 140)), spread=0.5)
    t = backtest.simulate(df, sig(df, 2, entry=100, stop=95, entry_type="market"), 0)
    assert t.exit_reason == "target2" and t.hit_t1
    assert t.r == pytest.approx(1.5)  # half at 1R, half at 2R


def test_stop_is_assumed_first_when_bar_touches_both():
    df = daily([100, 100, 100, 100], spread=0.5)
    df.iloc[3, df.columns.get_loc("high")] = 120
    df.iloc[3, df.columns.get_loc("low")] = 80
    t = backtest.simulate(df, sig(df, 1, entry=100, stop=95, entry_type="market"), 0)
    assert t.exit_reason == "stop" and t.r == pytest.approx(-1)


def test_stop_entry_cancelled_if_stop_hit_first():
    df = daily([100, 100, 90, 89, 88], spread=0.5)
    s = sig(df, 1, entry=105, stop=95, entry_type="stop", valid_bars=3)
    assert backtest.simulate(df, s, 0) is None


def test_breakeven_after_t1():
    df = daily([100, 100, 106, 112, 100, 95], spread=0.2)
    t = backtest.simulate(df, sig(df, 1, entry=100, stop=90, entry_type="market"), 0)
    assert t.hit_t1 and t.exit_reason == "breakeven"
    assert t.r == pytest.approx(0.5)


def test_costs_reduce_r():
    df = daily([100, 100, 100] + list(range(101, 140)), spread=0.5)
    t = backtest.simulate(df, sig(df, 2, entry=100, stop=95, entry_type="market"), 0.001)
    assert t.r == pytest.approx(1.5 - 0.1 / 5)


def test_intraday_closes_same_day():
    idx = pd.date_range("2024-01-02 09:15", "2024-01-02 15:25", freq="5min", tz=IST)
    df = pd.DataFrame({"open": 100.0, "high": 100.5, "low": 99.5, "close": 100.0, "volume": 1.0}, index=idx)
    s = Signal("t", "NIFTY", "intraday", "5m", 1, idx[5], 5, 100.0, 95.0, entry_type="market", max_hold_bars=500)
    t = backtest.simulate(df, s, 0)
    assert t.exit_reason == "eod" and pd.Timestamp(t.exit_time).time() <= pd.Timestamp("15:15").time()


# ---------------------------------------------------------------- scoring

def _trades(sym, regime, wins, losses):
    mk = lambda r: Trade("s", sym, 1, regime, "", "2024-01-01", "", 0, 0, 0, r, "", 1, False)
    return [mk(1.0)] * wins + [mk(-1.0)] * losses


def test_small_samples_are_shrunk():
    pool = _trades("A", "up", 50, 50) + _trades("B", "up", 4, 0)
    c = scoring.estimate(pool, "B", "up")
    assert 0.5 < c.probability < 0.7  # 4/4 wins must not read as 100%
    assert c.symbol_trades == 4 and c.grade == "Low sample"


def test_large_samples_dominate():
    pool = _trades("A", "up", 140, 60)
    assert scoring.estimate(pool, "A", "up").probability == pytest.approx(0.7, abs=0.02)


# ---------------------------------------------------------------- options

def test_put_call_parity():
    s, k, t, v, r = 22000, 22100, 7 / 365, 0.14, 0.065
    assert price(s, k, t, v, "CE") - price(s, k, t, v, "PE") == pytest.approx(s - k * math.exp(-r * t), abs=1e-6)


def test_implied_vol_roundtrip():
    p = price(22000, 22000, 10 / 365, 0.17, "CE")
    assert implied_vol(p, 22000, 22000, 10 / 365, "CE") == pytest.approx(0.17, abs=1e-4)


def test_atm_delta_near_half():
    assert greeks(22000, 22000, 7 / 365, 0.14, "CE")["delta"] == pytest.approx(0.5, abs=0.05)


def test_expiry_rules():
    from datetime import date
    nifty = upcoming_expiries(universe.INDICES["NIFTY"], date(2026, 12, 4))
    assert all(d.weekday() == 1 for d in nifty) and nifty[0] == date(2026, 12, 8)
    bn = upcoming_expiries(universe.INDICES["BANKNIFTY"], date(2026, 12, 4))
    assert bn[0] == date(2026, 12, 29)  # last Tuesday of December


def test_mapper_levels_and_sizing():
    df = daily(np.linspace(21000, 22000, 60), spread=50)
    s = Signal("t", "NIFTY", "positional", "1d", 1, df.index[-1], 59, 22000.0, 21800.0, max_hold_bars=10)
    o = map_signal(s, 22000.0, df["close"], 14.0, datetime(2026, 12, 4, 10, 0), 200000, 0.01)
    assert o.option_type == "CE" and o.strike == 21950  # one strike ITM
    assert o.premium_stop < o.premium_entry < o.premium_t1 < o.premium_t2
    assert o.lots is not None and o.max_loss <= 2000 + 1e-6


# ---------------------------------------------------------------- mStock helpers

def test_totp_rfc6238_vectors():
    import base64
    from src.brokers.mstock.auth import totp_now
    sec = base64.b32encode(b"12345678901234567890").decode()
    assert totp_now(sec, at=59, digits=8) == "94287082"
    assert totp_now(sec, at=1111111109, digits=8) == "07081804"


def test_mstock_candle_parsing_treats_stamps_as_ist():
    from src.brokers.mstock import MStockBase
    a = MStockBase.candles_from_rows([["2025-01-06T09:45:00+05", 1, 2, 0.5, 1.5, 100]])  # Type A style
    b = MStockBase.candles_from_rows([["2025-02-01 09:45", 1, 2, 0.5, 1.8, 100]])        # Type B style
    assert str(a.index[0]) == "2025-01-06 09:45:00+05:30" and a["close"].iloc[0] == 1.5
    assert str(b.index[0]) == "2025-02-01 09:45:00+05:30" and b["close"].iloc[0] == 1.8


def test_category_resolution_any_vs_all(monkeypatch):
    from src.marketdata import categories as c
    fake = {"FNO": {"SBIN", "HDFCBANK", "TCS"}, "BANKS": {"SBIN", "HDFCBANK", "YESBANK_X"}}
    monkeypatch.setattr(c, "all_categories", lambda: [c.Category("FNO", "", "", "fno"), c.Category("BANKS", "", "", "banks")])
    monkeypatch.setattr(c, "members", lambda cat: fake[cat.key])
    monkeypatch.setattr(c, "fno_stocks", lambda: fake["FNO"])
    assert c.resolve_stocks(["FNO", "BANKS"], "all") == ["HDFCBANK", "SBIN"]
    assert c.resolve_stocks(["FNO", "BANKS"], "any", fno_only=False) == ["HDFCBANK", "SBIN", "TCS", "YESBANK_X"]
    assert c.resolve_stocks(["BANKS"], "any", fno_only=True) == ["HDFCBANK", "SBIN"]


def test_type_b_error_detection():
    from src.brokers.mstock import MStockTypeB, MStockTypeA
    assert MStockTypeB._is_error(None, {"status": "false"}) and not MStockTypeB._is_error(None, {"status": "True"})
    assert MStockTypeA._is_error(None, {"status": "error"}) and not MStockTypeA._is_error(None, {"status": "success"})


def test_mstock_login_is_single_flight_and_pauses_after_failure(monkeypatch):
    """Many threads needing a session must cause at most one login attempt; a failure pauses retries."""
    import threading
    from src.brokers.mstock import MStockTypeA
    from src.brokers.mstock import common
    monkeypatch.setattr(common, "load_session", lambda *a: None)
    c = MStockTypeA("key1234", "user", "pw", totp_secret="JBSWY3DPEHPK3PXP")
    calls = []

    def failing_login(code):
        calls.append(code)
        raise common.MStockError("Your account is not allowed to login (MACM-RESTRICTED)")

    monkeypatch.setattr(c, "_do_login", failing_login)
    errors = []

    def worker():
        try:
            c.login()
        except Exception as e:
            errors.append(e)

    threads = [threading.Thread(target=worker) for _ in range(20)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert len(calls) == 1 and len(errors) == 20
    assert "paused" in str(errors[-1]) or "RESTRICTED" in str(errors[-1])


class _FakeResp:
    def __init__(self, body, status=200):
        self._b, self.status_code, self.headers = body, status, {"content-type": "application/json"}

    def json(self):
        return self._b

    def raise_for_status(self):
        pass


def _capture(monkeypatch, client, responses):
    sent = []

    def fake_request(method, url, data=None, json=None, params=None, headers=None, timeout=None):
        sent.append({"url": url, "form": data, "json": json, "headers": dict(headers)})
        return _FakeResp(responses[len(sent) - 1])

    monkeypatch.setattr(client.http, "request", fake_request)
    return sent


def test_type_b_login_requests_match_docs(monkeypatch):
    """docs/v1/typeB/User: login = JSON {clientcode,password,totp,state} without X-PrivateKey;
    verifytotp = JSON {refreshToken,totp} with X-PrivateKey."""
    from src.brokers.mstock import MStockTypeB
    from src.brokers.mstock import common
    monkeypatch.setattr(common, "load_session", lambda *a: None)
    monkeypatch.setattr(common, "save_session", lambda *a: None)
    c = MStockTypeB("KEYB1234", "MA0000001", "pw", None)
    sent = _capture(monkeypatch, c, [
        {"status": "true", "data": {"jwtToken": "REFRESH", "refreshToken": ""}},
        {"status": True, "data": {"jwtToken": "ACCESS"}},
    ])
    c.login("123456")
    login, totp = sent
    assert login["url"].endswith("/openapi/typeb/connect/login")
    assert login["json"] == {"clientcode": "MA0000001", "password": "pw", "totp": "", "state": ""}
    assert "X-PrivateKey" not in login["headers"] and login["headers"]["X-Mirae-Version"] == "1"
    assert totp["url"].endswith("/openapi/typeb/session/verifytotp")
    assert totp["json"] == {"refreshToken": "REFRESH", "totp": "123456"}
    assert totp["headers"]["X-PrivateKey"] == "KEYB1234" and "Authorization" not in totp["headers"]
    assert c.access_token == "ACCESS"


def test_type_b_login_always_verifies_totp(monkeypatch):
    """Even a 'Login Success' / is_activate response is only a pre-verification token: verifytotp must follow."""
    from src.brokers.mstock import MStockTypeB
    from src.brokers.mstock import common
    monkeypatch.setattr(common, "load_session", lambda *a: None)
    monkeypatch.setattr(common, "save_session", lambda *a: None)
    c = MStockTypeB("KEYB1234", "MA0000001", "pw", None)
    sent = _capture(monkeypatch, c, [{"status": True, "message": "Login Success", "data": {"is_activate": True, "jwtToken": "PRE"}},
                                     {"status": True, "data": {"jwtToken": "SESSION"}}])
    c.login("111111")
    assert len(sent) == 2 and sent[1]["json"] == {"refreshToken": "PRE", "totp": "111111"} and c.access_token == "SESSION"


def test_type_a_login_requests_match_docs(monkeypatch):
    """docs/v1/typeA/User: login = form {username,password}; verifytotp = form {api_key,totp}."""
    from src.brokers.mstock import MStockTypeA
    from src.brokers.mstock import common
    monkeypatch.setattr(common, "load_session", lambda *a: None)
    monkeypatch.setattr(common, "save_session", lambda *a: None)
    c = MStockTypeA("KEYA1234", "MA0000001", "pw", None)
    sent = _capture(monkeypatch, c, [{"status": "success", "data": {}}, {"status": "success", "data": {"access_token": "AT"}}])
    c.login("654321")
    assert sent[0]["url"].endswith("/openapi/typea/connect/login") and sent[0]["form"] == {"username": "MA0000001", "password": "pw"}
    assert sent[1]["url"].endswith("/openapi/typea/session/verifytotp") and sent[1]["form"] == {"api_key": "KEYA1234", "totp": "654321"}
    assert "X-PrivateKey" not in sent[0]["headers"] and c.access_token == "AT"


# ---------------------------------------------------------------- paper trades

def _row(option=True, direction=1):
    sig = {"symbol": "NIFTY", "strategy": "t", "style": "positional", "direction": direction,
           "stop": 21800.0, "target1": 22200.0, "target2": 22400.0}
    opt = {"option_type": "CE", "strike": 22000.0, "expiry": "2026-12-29", "iv": 0.14, "lot_size": 65, "lots": 2,
           "premium_entry": 250.0, "premium_stop": 170.0, "premium_t1": 340.0, "premium_t2": 430.0} if option else None
    return {"id": "x", "spot": 22000.0, "signal": sig, "option": opt}


def test_paper_option_trade_lifecycle(tmp_path):
    from src import paper
    book = paper.PaperBook(tmp_path / "p.db")
    tid = book.open_from_signal(_row(), entry_price=245.0)
    t = book.get(tid)
    assert t["qty"] == 130 and t["instrument"] == "OPTION"
    now = datetime(2026, 12, 10, 11, 0)
    up = paper.mark(t, 22300.0, now)
    assert up["price_source"] == "model" and up["pnl"] > 0 and up["level_status"] == "T1 hit"
    assert up["buy_value"] == 245.0 * 130
    down = paper.mark(t, 21750.0, now)
    assert down["pnl"] < 0 and down["level_status"] == "SL hit"
    book.close(tid, 300.0)
    closed = paper.mark(book.get(tid), None, now)
    assert closed["status"] == "closed" and closed["pnl"] == round((300 - 245) * 130, 2)
    s = paper.summary([closed])
    assert s["realized_pnl"] == closed["pnl"] and s["win_rate"] == 1.0
    import pytest as _p
    with _p.raises(ValueError):
        book.close(tid, 1.0)  # already closed


def test_paper_short_stock_pnl(tmp_path):
    from src import paper
    book = paper.PaperBook(tmp_path / "p.db")
    row = _row(option=False, direction=-1)
    row["signal"].update(stop=22200.0, target1=21800.0, target2=21600.0)
    tid = book.open_from_signal(row, qty=10)
    m = paper.mark(book.get(tid), 21900.0, datetime(2026, 12, 10, 11, 0))
    assert m["instrument"] == "STOCK" and m["pnl"] == 1000.0 and m["r_now"] == 0.5


def test_paper_mark_has_no_phantom_pnl_from_rounding(tmp_path):
    """A just-opened option position marked at the same model price must show ~0 P&L."""
    from src import paper
    from src.options import price as bs
    book = paper.PaperBook(tmp_path / "p.db")
    row = _row()
    row["option"].update(strike=22000.0, iv=0.14, expiry="2026-12-29")
    now = datetime(2026, 12, 10, 11, 0)
    years = (datetime(2026, 12, 29, 15, 30) - now).total_seconds() / (365 * 86400)
    model = bs(22000.0, 22000.0, years, 0.14, "CE")
    tid = book.open_from_signal(row, entry_price=paper.to_tick(model))
    m = paper.mark(book.get(tid), 22000.0, now)
    assert m["pnl"] == 0.0 and m["current_price"] == paper.to_tick(model)


def test_paper_entries_snap_to_tick_and_persist(tmp_path):
    """Off-grid option entries are stored on the ₹0.05 grid, and trades survive reopening the book."""
    from src import paper
    db = tmp_path / "p.db"
    tid = paper.PaperBook(db).open_from_signal(_row(), entry_price=2.91)
    assert paper.PaperBook(db).get(tid)["entry_price"] == 2.90  # new book instance = app restart


def test_numba_simulator_matches_python():
    """The compiled kernel and the pure-Python loop must produce identical trades."""
    from src import backtest, kernels
    if not kernels.HAVE_NUMBA:
        return
    rng = np.random.default_rng(3)
    df = daily(1000 + rng.normal(0, 10, 800).cumsum(), spread=6)
    bars = backtest.Bars(df)
    for i in range(50, 780, 7):
        for d in (1, -1):
            for et in ("market", "stop"):
                s = sig(df, i, direction=d, entry=df["close"].iloc[i] + d * 2, stop=df["close"].iloc[i] - d * 15,
                        entry_type=et, valid_bars=3, max_hold_bars=10)
                a = backtest.simulate(bars, s, 0.0005)
                b = backtest._simulate_py(bars, s, 0.0005)
                assert (a is None) == (b is None)
                if a:
                    assert (a.exit_time, a.exit_reason, round(a.r, 9)) == (b.exit_time, b.exit_reason, round(b.r, 9))


def test_atomic_parquet_write_replaces_whole_file(tmp_path):
    from src.marketdata.fileio import read_parquet_retry, write_parquet_atomic
    p = tmp_path / "x.parquet"
    write_parquet_atomic(pd.DataFrame({"a": [1, 2]}), p)
    write_parquet_atomic(pd.DataFrame({"a": [3, 4, 5]}), p)
    assert read_parquet_retry(p)["a"].tolist() == [3, 4, 5]
    assert [f.name for f in tmp_path.iterdir()] == ["x.parquet"]  # no temp files left behind


# ---------------------------------------------------------------- pattern discovery

def test_wilson_lower_bound_penalises_small_samples():
    from src.research.discover import wilson_lower
    small, big = wilson_lower(np.array([8]), np.array([10])), wilson_lower(np.array([800]), np.array([1000]))
    assert small[0] < 0.6 < big[0] < 0.8  # same 80% win rate, far less certain with 10 trades


def test_rule_combos_skip_mutually_exclusive_atoms():
    from src.research.atoms import ATOMS
    from src.research.discover import _combos
    names = list(ATOMS)
    combos = _combos(len(names), names)
    mon, tue = names.index("mon"), names.index("tue")
    assert not any({mon, tue} <= set(c) for c in combos.tolist())


def test_bitset_counting_matches_numpy():
    from src.research.discover import _count_combos, _pack
    rng = np.random.default_rng(0)
    atoms = rng.random((3, 1000)) < 0.4
    mask = rng.random(1000) < 0.5
    counts = _count_combos(np.vstack([_pack(a) for a in atoms]), np.array([[0, 1, -1], [0, 1, 2]]), _pack(mask)[None, :])
    assert counts[0, 0] == int((atoms[0] & atoms[1] & mask).sum())
    assert counts[1, 0] == int((atoms[0] & atoms[1] & atoms[2] & mask).sum())


def test_snapshot_import_skips_personal_and_unsafe_paths(tmp_path, monkeypatch):
    import zipfile
    from src import snapshot
    monkeypatch.setattr(snapshot, "DATA", tmp_path / "data")
    z = tmp_path / "s.zip"
    with zipfile.ZipFile(z, "w") as zf:
        zf.writestr("candles/yahoo/NIFTY_1d.parquet", b"x")
        zf.writestr("paper.db", b"personal")          # not in INCLUDE: must be skipped
        zf.writestr("../evil.txt", b"x")              # path traversal: must be skipped
    assert snapshot.import_(z) == 1
    assert (tmp_path / "data/candles/yahoo/NIFTY_1d.parquet").exists()
    assert not (tmp_path / "data/paper.db").exists() and not (tmp_path / "evil.txt").exists()


# ---------------------------------------------------------------- option replay

def test_stt_schedule_by_date():
    from datetime import date
    from src.research.option_replay import stt_rate
    assert stt_rate(date(2015, 1, 1)) == 0.00017
    assert stt_rate(date(2020, 1, 1)) == 0.0005
    assert stt_rate(date(2024, 1, 1)) == 0.000625
    assert stt_rate(date(2025, 1, 1)) == 0.001


def test_option_price_never_below_intrinsic():
    from src.research.option_replay import _fair
    assert _fair(44.0, 893.9, 840.0, 1) >= (893.9 - 840.0) * 0.98   # stale settle below intrinsic is lifted
    assert _fair(10.0, 100.0, 120.0, 1) == 10.0                      # OTM call keeps its price


def test_pick_contract_uses_only_traded_itm_strikes(monkeypatch):
    from datetime import date
    from src.research import option_replay as R
    chain = pd.DataFrame({
        "symbol": "ABC", "cp": "CE", "expiry": pd.Timestamp("2020-02-27"), "spot": 100.0,
        "strike": [90.0, 95.0, 100.0, 105.0], "settle": [11.0, 7.0, 3.0, 1.0], "volume": [5, 0, 9, 50],
    })
    monkeypatch.setattr(R, "_chain", lambda d, index: chain)
    con = R.pick_contract("ABC", date(2020, 1, 10), 1, False, 30, 65, True, 0.05)
    assert con["strike"] == 90.0  # 95 (target) untraded; 105 is OTM so never chosen; 90 is the nearest traded ITM


def test_pick_contract_otm_and_atm(monkeypatch):
    from datetime import date
    from src.research import option_replay as R
    chain = pd.DataFrame({
        "symbol": "ABC", "cp": "CE", "expiry": pd.Timestamp("2020-02-27"), "spot": 100.0,
        "strike": [90.0, 95.0, 100.0, 105.0], "settle": [11.0, 7.0, 3.0, 1.0], "volume": [5, 3, 9, 50],
    })
    monkeypatch.setattr(R, "_chain", lambda d, index: chain)
    assert R.pick_contract("ABC", date(2020, 1, 10), 1, False, 30, 65, True, -0.05)["strike"] == 105.0  # OTM
    assert R.pick_contract("ABC", date(2020, 1, 10), 1, False, 30, 65, True, 0.0)["strike"] == 100.0   # ATM


# ---------------------------------------------------------------- portfolio risk limits

def test_risk_limits_sector_cap_and_slots(monkeypatch):
    from src import risk
    monkeypatch.setattr(risk, "sector_of", lambda s: {"HDFCBANK": "Fin", "ICICIBANK": "Fin", "SBIN": "Fin", "TCS": "IT"}.get(s, "Other"))
    sug = [{"signal": {"symbol": s}, "option": {"max_loss": 1000}} for s in ["HDFCBANK", "ICICIBANK", "SBIN", "TCS"]]
    state = {"open_positions": 0, "open_risk": 0.0, "new_today": 0, "pnl_today_pct": 0.0, "sectors": {}, "open_symbols": []}
    out = risk.apply_limits(sug, state, 200000, {"max_per_sector": 2, "max_open_positions": 5})
    assert [s["risk"]["allowed"] for s in out] == [True, True, False, True]   # 3rd bank blocked by sector cap
    assert "sector limit" in out[2]["risk"]["reasons"][0]


def test_risk_limits_daily_loss_blocks_everything():
    from src import risk
    sug = [{"signal": {"symbol": "NIFTY"}, "option": {"max_loss": 500}}]
    state = {"open_positions": 0, "open_risk": 0.0, "new_today": 0, "pnl_today_pct": -0.04, "sectors": {}, "open_symbols": []}
    assert risk.apply_limits(sug, state, 200000, {})[0]["risk"]["allowed"] is False


def test_alerts_are_deduplicated_and_respect_filters(tmp_path, monkeypatch):
    from src import alerts
    monkeypatch.setattr(alerts, "DB", tmp_path / "a.db")
    monkeypatch.setattr(alerts, "_send_telegram", lambda text: False)
    row = {"id": "x|NIFTY|t|1", "confidence": {"probability": 0.7}, "blocked": False,
           "signal": {"symbol": "NIFTY", "strategy": "turn_of_month", "direction": 1, "entry": 1.0, "stop": 0.9, "target1": 1.1},
           "option": {"strike": 25000, "option_type": "CE", "expiry": "2026-12-29", "premium_entry": 100}}
    low = dict(row, id="y", confidence={"probability": 0.4})
    blocked = dict(row, id="z", blocked=True)
    assert alerts.check_suggestions([row, low, blocked], {"alert_min_confidence": 0.6}) == 1
    assert alerts.check_suggestions([row], {"alert_min_confidence": 0.6}) == 0   # same alert never repeats
    assert len(alerts.recent()) == 1


def test_replay_verdicts():
    from src.research import verdicts
    if not verdicts.FILE.exists():
        return
    tom = verdicts.verdict("turn_of_month", "NIFTY", True)
    assert tom["type"] == "replay" and "Real NSE option prices" in tom["message"]
    stock_tom = verdicts.verdict("turn_of_month", "RELIANCE", False)
    assert stock_tom["level"] == "warn" and "No real-premium evidence" in stock_tom["message"]
    mom = verdicts.verdict("momentum_12_1", "RELIANCE", False)
    assert mom["level"] == "warn"
    assert verdicts.verdict("supertrend_pullback", "NIFTY", True) is None


def test_type_b_option_chain_from_scrip_master(monkeypatch):
    """Type B master: 'symbol' = underlying, 'name' = contract; chain = nearest strikes + one LTP quote."""
    from datetime import date, timedelta
    import pandas as pd
    from src.brokers.mstock import MStockTypeB
    from src.brokers.mstock import common
    monkeypatch.setattr(common, "load_session", lambda *a: "TOKEN")
    c = MStockTypeB("KEYB1234", "MA0000001", "pw", None)
    exp = date.today() + timedelta(days=5)
    tag = exp.strftime("%d%b%Y")
    rows = [{"token": 100 + i, "symbol": "NIFTY", "name": f"NIFTY{k}{cp}", "expiry": tag, "strike": float(k),
             "lotsize": 65, "instrumenttype": "OPTIDX", "exch_seg": "NFO", "tick_size": 0.05}
            for i, (k, cp) in enumerate((k, cp) for k in range(25000, 26050, 50) for cp in ("CE", "PE"))]
    rows.append({"token": 1, "symbol": "RELIANCE", "name": "RELIANCE-EQ", "expiry": None, "strike": None,
                 "lotsize": 1, "instrumenttype": "EQ", "exch_seg": "NSE", "tick_size": 0.05})
    c._master = pd.DataFrame(rows)
    assert c.resolve("NIFTY") == ("NSE", "26000")       # index not in master -> verified token
    assert c.lot_size("NIFTY") == 65 and c.expiries("NIFTY") == [exp]
    sent = []

    def fake_call(method, path, **kw):
        sent.append(kw["json_body"])
        toks = kw["json_body"]["exchangeTokens"]
        if "NSE" in toks:
            return {"status": True, "data": {"fetched": [{"exchange": "NSE", "symbolToken": "26000", "ltp": 25510.0}]}}
        return {"status": True, "data": {"fetched": [{"exchange": "NFO", "symbolToken": t, "ltp": 10.0} for t in toks["NFO"]]}}

    monkeypatch.setattr(c, "_call", fake_call)
    monkeypatch.setattr(c, "CHAIN_STRIKES_EACH_SIDE", 2)
    ch = c.option_chain("NIFTY")
    assert ch.spot == 25510.0 and ch.expiry == exp
    assert sorted({q.strike for q in ch.quotes}) == [25450.0, 25500.0, 25550.0, 25600.0]
    assert {q.option_type for q in ch.quotes} == {"CE", "PE"} and len(sent) == 2


# ---------------------------------------------------------------- read-only safety guards
def test_orders_disabled_constant_not_configurable(monkeypatch):
    import importlib
    from src import safety
    for k in ("ORDERS_ENABLED", "ENABLE_ORDERS", "LIVE_TRADING", "DRY_RUN"):
        monkeypatch.setenv(k, "true")
    assert importlib.reload(safety).ORDERS_ENABLED is False


def test_every_broker_refuses_order_actions():
    import pytest
    from src.brokers.mstock import MStockTypeA, MStockTypeB
    from src.brokers.yahoo import YahooClient
    from src.safety import TradingDisabled
    brokers = [YahooClient(), MStockTypeA("KEYA1234", "u", "p", None), MStockTypeB("KEYB1234", "u", "p", None)]
    for b in brokers:
        for m in ("place_order", "modify_order", "cancel_order", "exit_position"):
            with pytest.raises(TradingDisabled):
                getattr(b, m)("NIFTY", "BUY", 1)


def test_mstock_order_endpoints_blocked_before_network(monkeypatch):
    """Order/position endpoints are refused by the request helper and the transport adapter; nothing is sent."""
    import pytest
    import requests
    from src.brokers.mstock import MStockTypeA, MStockTypeB
    from src.safety import TradingDisabled, check_broker_request

    def no_network(*a, **k):
        raise AssertionError("network must not be reached")

    monkeypatch.setattr(requests.adapters.HTTPAdapter, "send", no_network)
    for cls in (MStockTypeA, MStockTypeB):
        c = cls("KEY12345", "u", "p", None)
        c.access_token = "T"
        for method, path in [("POST", "typea/orders/regular"), ("POST", "typeb/orders/regular"),
                             ("PUT", "typeb/orders/regular/123"), ("DELETE", "typea/orders/regular/123"),
                             ("POST", "typeb/orders/cancel"), ("POST", "typea/portfolio/convertposition"),
                             ("POST", "typeb/gtt/create"), ("POST", "typea/orders/basket"),
                             ("GET", "typeb/instruments/quote"), ("POST", "typea/instruments/scriptmaster")]:
            with pytest.raises(TradingDisabled):
                c._call(method, path)
            # Even a hand-built request on the client's session is stopped at the transport layer.
            with pytest.raises(TradingDisabled):
                c.http.request(method, "https://api.mstock.trade/openapi/" + path)
    for method, path in [("POST", "typeb/connect/login"), ("POST", "typeb/session/verifytotp"),
                         ("POST", "typeb/instruments/quote"), ("POST", "typeb/instruments/historical"),
                         ("GET", "typeb/instruments/OpenAPIScripMaster"), ("GET", "typea/instruments/scriptmaster"),
                         ("GET", "typea/instruments/historical/NSE/2885/day"), ("GET", "typea/instruments/quote/ltp"),
                         ("GET", "typeb/GetOptionChain/2/1429972200/25"), ("GET", "typeb/getoptionchainmaster/2")]:
        check_broker_request(method, path)  # read-only endpoints stay allowed


def test_no_order_endpoints_in_source():
    """No module except src/safety.py may reference broker order endpoints."""
    import re
    from pathlib import Path
    root = Path(__file__).resolve().parents[1]
    pat = re.compile(r"orders/|/orders\b|placeorder|place_order\(|modifyorder|cancelorder|convertposition|gtt/",
                     re.IGNORECASE)
    hits = []
    for f in list((root / "src").rglob("*.py")) + list((root / "scripts").rglob("*.py")):
        if f.name == "safety.py":
            continue
        for i, line in enumerate(f.read_text(encoding="utf-8").splitlines(), 1):
            if pat.search(line):
                hits.append(f"{f.relative_to(root)}:{i}: {line.strip()}")
    assert not hits, hits


def test_api_has_no_order_routes_and_refuses_order_paths():
    import asyncio
    from types import SimpleNamespace
    from src.api.app import app, order_routes, refuse_order_requests, status
    assert order_routes(app) == []

    async def passthrough(_req):
        return "routed"

    for path in ("/api/orders", "/api/order/place", "/api/gtt", "/api/basket", "/api/squareoff"):
        req = SimpleNamespace(url=SimpleNamespace(path=path))
        r = asyncio.run(refuse_order_requests(req, passthrough))
        assert r.status_code == 403
    ok = SimpleNamespace(url=SimpleNamespace(path="/api/paper"))
    assert asyncio.run(refuse_order_requests(ok, passthrough)) == "routed"
    assert status()["orders_enabled"] is False


def test_payoff_single_and_spreads():
    from src.options.payoff import Leg, analyse
    # Long call: lose the premium below the strike, unlimited upside, break-even = strike + premium.
    a = analyse([Leg("BUY", "CE", 100, 5, 10)], spot=100, iv=0.2, days_to_expiry=10)
    assert a["breakevens"] == [105.0] and a["max_loss"] == -50.0 and a["max_profit_unlimited"]
    assert a["capital"] == 50.0 and a["net_premium"] == -50.0
    # Long put: max profit at S=0.
    p = analyse([Leg("BUY", "PE", 100, 4, 1)], spot=100, iv=0.2, days_to_expiry=10)
    assert p["breakevens"] == [96.0] and p["max_profit"] == 96.0 and p["max_loss"] == -4.0
    # Bull call spread 100/110 for 4 debit: BE 104, max profit 6, max loss 4.
    s = analyse([Leg("BUY", "CE", 100, 6, 1), Leg("SELL", "CE", 110, 2, 1)], spot=102, iv=0.2, days_to_expiry=5)
    assert s["breakevens"] == [104.0] and s["max_profit"] == 6.0 and s["max_loss"] == -4.0
    # Bull put credit spread 95/90 for 2 credit: BE 93, max profit 2, max loss 3, capital ~ max loss.
    c = analyse([Leg("SELL", "PE", 95, 3, 1), Leg("BUY", "PE", 90, 1, 1)], spot=100, iv=0.2, days_to_expiry=5)
    assert c["breakevens"] == [93.0] and c["max_profit"] == 2.0 and c["max_loss"] == -3.0 and c["capital"] == 3.0
    # Naked short call: unlimited loss, no capital estimate.
    n = analyse([Leg("SELL", "CE", 100, 5, 1)], spot=100, iv=0.2, days_to_expiry=5)
    assert n["max_loss_unlimited"] and n["capital"] is None
    # Iron condor: two break-evens.
    ic = analyse([Leg("SELL", "PE", 95, 2, 1), Leg("BUY", "PE", 90, 1, 1),
                  Leg("SELL", "CE", 105, 2, 1), Leg("BUY", "CE", 110, 1, 1)], spot=100, iv=0.2, days_to_expiry=5)
    assert ic["breakevens"] == [93.0, 107.0] and ic["max_profit"] == 2.0 and ic["max_loss"] == -3.0
    assert len(a["curve"]) == 81 and a["curve"][0]["today"] is not None


def test_type_b_positions_and_holdings_read_only(monkeypatch):
    from src.brokers.mstock import MStockTypeB
    from src.brokers.mstock import common
    from src.safety import check_broker_request, TradingDisabled
    import pytest
    monkeypatch.setattr(common, "load_session", lambda *a: "TOKEN")
    c = MStockTypeB("KEYB1234", "MA0000001", "pw", None)
    calls = []

    def fake_call(method, path, **kw):
        check_broker_request(method, path)  # every call must be allowlisted read-only
        calls.append((method, path))
        if path.endswith("positions"):
            return {"status": "true", "data": [
                {"exchange": "NSE", "symboltoken": "50374", "producttype": "CARRYFORWARD", "tradingsymbol": "",
                 "symbolname": "NIFTY-07Nov2024-24000-CE", "instrumenttype": "OPTIDX", "netqty": "50",
                 "netprice": "800.5", "strikeprice": "24000", "optiontype": "CE", "expirydate": "07-Nov-2024", "lotsize": "25"},
                {"exchange": "NSE", "symboltoken": "1", "symbolname": "X-closed", "instrumenttype": "OPTIDX", "netqty": "0"}]}
        if path.endswith("holdings"):
            return {"status": "true", "data": [{"tradingsymbol": "ABC", "isin": "INE1", "quantity": 10, "averageprice": 30,
                                                "ltp": 84.7, "symboltoken": "11377"}]}
        return {"status": True, "data": {"fetched": [{"exchange": "NFO", "symbolToken": "50374", "ltp": 810.5}]}}

    monkeypatch.setattr(c, "_call", fake_call)
    pos = c.positions()
    assert len(pos) == 1 and pos[0]["symbol"] == "NIFTY" and pos[0]["exchange"] == "NFO"
    assert pos[0]["qty"] == 50 and pos[0]["ltp"] == 810.5 and pos[0]["pnl"] == 500.0
    h = c.holdings()
    assert h[0]["qty"] == 10 and h[0]["pnl"] == 547.0
    assert ("GET", "typeb/portfolio/positions") in calls and ("GET", "typeb/portfolio/holdings") in calls
    with pytest.raises(TradingDisabled):
        check_broker_request("POST", "typeb/portfolio/convertposition")
    with pytest.raises(TradingDisabled):
        check_broker_request("POST", "typeb/portfolio/positions")  # wrong method is refused too


def test_risk_counts_real_positions():
    from src import risk
    from src.broker_positions import as_risk_positions
    data = {"positions": [{"symbol": "CANBK", "qty": 100, "avg_price": 4.0, "option_type": "CE", "pnl": 10},
                          {"symbol": "NIFTY", "qty": -65, "avg_price": 100.0, "option_type": "PE", "pnl": -5}]}
    real = as_risk_positions(data)
    assert real[0]["risk"] == 400.0 and real[1]["risk"] is None   # short option: no capped risk
    st = risk.portfolio_state([], 100000, broker_positions=real)
    assert st["open_positions"] == 2 and st["open_risk"] == 400.0 and "CANBK" in st["open_symbols"]
    assert st["broker_uncapped"] == ["NIFTY"]
    assert risk.portfolio_state([], 100000)["open_positions"] == 0
