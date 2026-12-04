r"""Discover mStock Type A response formats and data limits for this account.

Usage:  .venv\Scripts\python scripts\mstock_probe.py --type A|B [--totp 123456]
(--totp is only needed when MSTOCK_TOTP_SECRET is not set in .env.)

Prints structure only, never credentials or tokens. Raw market-data samples go to data/mstock/probe/.
"""
from __future__ import annotations

import argparse
import json
import sys
import traceback
from datetime import date, datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from dotenv import load_dotenv  # noqa: E402

load_dotenv()

import pandas as pd  # noqa: E402

from src.brokers.mstock import CACHE, make_client  # noqa: E402
from src.marketdata.store import load_cached  # noqa: E402

OUT = CACHE / "probe"
TYPE = "A"


def section(title):
    print(f"\n=== {title}")


def save(name, obj):
    OUT.mkdir(parents=True, exist_ok=True)
    name = f"{TYPE}_{name}"
    text = json.dumps(obj, indent=1, default=str) if not isinstance(obj, (bytes, str)) else (
        obj.decode("utf-8", "replace") if isinstance(obj, bytes) else obj)
    (OUT / name).write_text(text[:200_000], encoding="utf-8")


def shape(obj, depth=0, max_items=3):
    """Short structural summary of a JSON value."""
    pad = "  " * depth
    if isinstance(obj, dict):
        lines = []
        for k, v in list(obj.items())[:25]:
            if isinstance(v, (dict, list)):
                lines.append(f"{pad}{k}: {type(v).__name__}({len(v)})")
                if depth < 3:
                    lines.append(shape(v, depth + 1))
            else:
                lines.append(f"{pad}{k}: {str(v)[:60]!r}")
        return "\n".join(lines)
    if isinstance(obj, list):
        return "\n".join(shape(x, depth, max_items) if isinstance(x, (dict, list)) else f"{pad}- {str(x)[:80]!r}"
                         for x in obj[:max_items])
    return f"{pad}{str(obj)[:80]!r}"


def step(title, fn):
    section(title)
    try:
        return fn()
    except Exception as e:
        print(f"FAILED: {type(e).__name__}: {e}")
        traceback.print_exc(limit=1)
        return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--type", default="A", choices=["A", "B", "a", "b"], help="mStock API type")
    ap.add_argument("--totp", help="6-digit code from the authenticator app (if no TOTP secret in .env)")
    args = ap.parse_args()

    global TYPE
    TYPE = args.type.upper()
    c = make_client(args.type)
    print(f"mStock Type {c.kind}")
    step("login", lambda: (c.login(args.totp) if (args.totp or not c.logged_in) else None, print("ok, session cached"))[1])

    def master():
        m = c.instruments(refresh=True)
        print(f"rows={len(m)}  columns={list(m.columns)}")
        for col in ("exchange", "segment", "instrument_type"):
            if col in m.columns:
                print(f"{col}: {m[col].astype(str).value_counts().head(12).to_dict()}")
        ts = next(col for col in ("tradingsymbol", "trading_symbol", "symbol") if col in m.columns)
        for pat in ["NIFTY 50", "NIFTY BANK", "SENSEX", "INDIA VIX", "NIFTY FIN", "NIFTY MID SELECT"]:
            hit = m[m[ts].astype(str).str.upper().str.startswith(pat)].head(3)
            print(f"\n-- rows starting {pat!r}:\n{hit.to_string()[:1200]}")
        for name in ["RELIANCE", "NIFTY", "BANKNIFTY"]:
            if "name" in m.columns:
                hit = m[m["name"].astype(str).str.upper() == name].head(4)
                print(f"\n-- name == {name}:\n{hit.to_string()[:1500]}")
        return m

    step("scrip master", master)

    def resolve():
        for s in ["NIFTY", "BANKNIFTY", "FINNIFTY", "SENSEX", "INDIAVIX", "RELIANCE", "HDFCBANK"]:
            try:
                print(s, "->", c.resolve(s), "lot", c.lot_size(s), "next expiries", c.expiries(s)[:3])
            except Exception as e:
                print(s, "-> FAILED", e)

    step("resolve symbols", resolve)

    def resolve_watchlist():
        """Every symbol the app will scan must map to an mStock instrument before switching sources."""
        from src.engine import load_settings
        wl = load_settings()["watchlist"]
        missing = []
        for s in wl:
            try:
                c.resolve(s)
            except Exception as e:
                missing.append(f"{s} ({e})")
        print(f"{len(wl) - len(missing)}/{len(wl)} watchlist symbols resolved")
        for m in missing:
            print("   NOT FOUND:", m)

    step("resolve your whole watchlist", resolve_watchlist)

    def hist_compare():
        end = datetime.now()
        for sym in ["RELIANCE", "NIFTY"]:
            df = c.historical(sym, "5m", end - timedelta(days=5), end)
            print(f"{sym} 5m: {len(df)} bars, {df.index.min()} .. {df.index.max()}")
            print(df.head(3).to_string())
            y = load_cached(sym, "5m", "yahoo")
            j = df.join(y, rsuffix="_yahoo", how="inner")
            if len(j):
                diff = (j["close"] - j["close_yahoo"]).abs() / j["close_yahoo"]
                print(f"  vs Yahoo on {len(j)} common bars: median |close diff| = {diff.median():.5%}, max = {diff.max():.4%}")
                shifted = df.copy()
                shifted.index = shifted.index - pd.Timedelta(minutes=5)
                j2 = shifted.join(y, rsuffix="_yahoo", how="inner")
                d2 = ((j2["close"] - j2["close_yahoo"]).abs() / j2["close_yahoo"]).median()
                print(f"  if mStock stamps are bar END times: median diff = {d2:.5%} (smaller -> stamps are end times)")
            else:
                print("  no overlapping timestamps with Yahoo cache (timezone/stamp mismatch?)")
            save(f"hist_{sym}_5m.json", df.reset_index().astype(str).values.tolist()[:50])

    step("historical 5m + alignment vs Yahoo", hist_compare)

    def depth():
        today = date.today()
        for interval, ages in (("5m", [30, 90, 180, 365, 730]), ("1d", [365, 1825, 3650])):
            for age in ages:
                start = datetime.combine(today - timedelta(days=age), datetime.min.time())
                try:
                    df = c.historical("RELIANCE", interval, start, start + timedelta(days=6))
                    print(f"{interval} ~{age}d ago: {len(df)} bars" + (f" ({df.index.min().date()})" if len(df) else ""))
                except Exception as e:
                    print(f"{interval} ~{age}d ago: FAILED {e}")

    step("history depth (RELIANCE)", depth)

    step("LTP quote", lambda: print(c.quote(["RELIANCE", "NIFTY", "BANKNIFTY"])))

    def chain():
        for ex in ("1", "2", "5"):
            try:
                body = c._call("GET", f"type{c.kind.lower()}/getoptionchainmaster/{ex}")
                print(f"\n-- option chain master exchange_id={ex}:\n{shape(body)}")
                save(f"optchain_master_{ex}.json", body)
            except Exception as e:
                print(f"master {ex}: FAILED {e}")

    step("option chain master", chain)
    print(f"\nRaw samples written to {OUT}. Share the console output (it contains no credentials).")


if __name__ == "__main__":
    main()
