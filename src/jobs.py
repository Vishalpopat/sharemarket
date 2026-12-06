"""Heavy background jobs run in their own process so the API stays responsive.

    python -m src.jobs backtest [--source yahoo|mstock_a|mstock_b]

The API starts these with subprocess and only reads their results from disk (backtest JSON, models).
"""
from __future__ import annotations

import argparse
import logging
import subprocess
import sys
from pathlib import Path
from typing import Optional

ROOT = Path(__file__).resolve().parents[1]


def run_backtests(source: str) -> None:
    from .brokers import get_broker
    from .engine import Engine, load_settings
    engine = Engine(get_broker(source))
    engine.run_backtests(load_settings()["watchlist"])


def spawn(job: str, source: str) -> subprocess.Popen:
    """Start a job in a separate Python process (same interpreter / venv)."""
    log_path = ROOT / "data" / f"job_{job}.log"
    log_path.parent.mkdir(parents=True, exist_ok=True)
    fh = open(log_path, "a", encoding="utf-8")
    return subprocess.Popen([sys.executable, "-m", "src.jobs", job, "--source", source], cwd=ROOT,
                            stdout=fh, stderr=subprocess.STDOUT)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    ap = argparse.ArgumentParser()
    ap.add_argument("job", choices=["backtest"])
    ap.add_argument("--source", default="yahoo")
    a = ap.parse_args()
    if a.job == "backtest":
        run_backtests(a.source)
