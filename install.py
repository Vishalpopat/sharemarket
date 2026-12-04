"""One-step setup for the Options Signal Engine. Works on Windows, macOS and Linux.

    python install.py              # full setup
    python install.py --offline    # Python packages from the local uv cache only (no download)
    python install.py --skip-web   # don't install/build the web UI
    python install.py --skip-tests # don't run the tests at the end
    python install.py --snapshot data_snapshot_20261204.zip   # start with market data from another PC

Steps: check Python 3.11+ -> create/reuse .venv -> install requirements.txt -> create .env from
.env.example if missing -> npm install + build the UI (Node.js 18+) -> run tests.
Then start the app with run_app.bat (Windows) or ./run_app.sh (macOS/Linux).
"""
from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
VENV = ROOT / ".venv"
WINDOWS = os.name == "nt"
VENV_PY = VENV / ("Scripts/python.exe" if WINDOWS else "bin/python")


def step(msg: str) -> None:
    print(f"\n==> {msg}", flush=True)


def fail(msg: str) -> None:
    print(f"\nERROR: {msg}", file=sys.stderr)
    sys.exit(1)


def run(cmd: list, cwd: Path = ROOT) -> int:
    print("   $", " ".join(str(c) for c in cmd), flush=True)
    return subprocess.call([str(c) for c in cmd], cwd=cwd, shell=False)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--offline", action="store_true", help="install only from the local uv cache")
    ap.add_argument("--skip-web", action="store_true", help="skip npm install/build")
    ap.add_argument("--skip-tests", action="store_true", help="skip the test run")
    ap.add_argument("--snapshot", metavar="ZIP", help="restore market data exported on another PC "
                                                       "(python -m src.snapshot export)")
    args = ap.parse_args()

    step("Checking Python")
    if sys.version_info < (3, 11):
        fail(f"Python {sys.version.split()[0]} found; 3.11 or newer is required (python.org).")
    print(f"   Python {sys.version.split()[0]} at {sys.executable}")
    uv = shutil.which("uv")
    print(f"   {'uv found: using it for installs' if uv else 'uv not found: using pip'}")
    if args.offline and not uv:
        fail("--offline needs uv (it installs from the uv cache).")

    step("Virtual environment (.venv)")
    if VENV_PY.exists():
        print("   Reusing existing .venv")
    elif uv:
        if run([uv, "venv", VENV, "--python", sys.executable]):
            fail("uv venv failed")
    else:
        if run([sys.executable, "-m", "venv", VENV]):
            fail("python -m venv failed")

    step("Installing Python packages (requirements.txt)")
    if uv:
        cmd = [uv, "pip", "install", "--python", VENV_PY, "-r", "requirements.txt"]
        if args.offline:
            cmd.append("--offline")
        code = run(cmd)
    else:
        run([VENV_PY, "-m", "ensurepip", "--upgrade"])
        code = run([VENV_PY, "-m", "pip", "install", "-r", "requirements.txt"])
    if code:
        fail("Package install failed. If your network blocks PyPI, install on another network "
             "or use --offline with packages already in the uv cache.")

    step("Configuration (.env)")
    env, example = ROOT / ".env", ROOT / ".env.example"
    if env.exists():
        print("   .env already exists: left unchanged")
    else:
        shutil.copyfile(example, env)
        print("   Created .env from .env.example. Fill in MSTOCK_* only if you use mStock; Yahoo needs nothing.")

    if args.snapshot:
        step("Restoring market data snapshot")
        if run([VENV_PY, "-m", "src.snapshot", "import", Path(args.snapshot).resolve()]):
            fail("snapshot restore failed")

    if not args.skip_web:
        step("Web UI (npm install + build)")
        npm = shutil.which("npm")
        if not npm:
            print("   Node.js/npm not found: skipping the UI. Install Node.js 18+ (nodejs.org) and rerun.")
        else:
            web = ROOT / "web"
            if run([npm, "install"], cwd=web) or run([npm, "run", "build"], cwd=web):
                fail("UI install/build failed")

    if not args.skip_tests:
        step("Running tests")
        if run([VENV_PY, "-m", "pytest", "tests", "-q"]):
            print("   Some tests failed (see above). The app may still run.")

    launcher = "run_app.bat" if WINDOWS else "./run_app.sh"
    print(f"\nSetup complete. Start the app with:  {launcher}   then open http://localhost:8000")


if __name__ == "__main__":
    main()
