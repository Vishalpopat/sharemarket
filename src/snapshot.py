"""Copy market data between PCs without putting it in git.

    python -m src.snapshot export [out.zip]     # zip market data from ./data
    python -m src.snapshot import <file.zip>    # restore it into ./data (existing files are kept unless newer)

Included: candle cache, option-chain history, NSE category lists, backtests, confidence models and
discovered patterns. Excluded on purpose: paper trades, journal, settings and broker files, which are
personal; the mStock session file lives outside data/ and is never touched.
"""
from __future__ import annotations

import sys
import zipfile
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
INCLUDE = ["candles", "optionchain", "universe", "backtests", "models", "research"]
EXCLUDE_SUFFIX = {".tmp", ".lock"}


def export(out: Path | None = None) -> Path:
    out = out or ROOT / f"data_snapshot_{date.today():%Y%m%d}.zip"
    n = 0
    with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        for folder in INCLUDE:
            base = DATA / folder
            if not base.exists():
                continue
            for f in base.rglob("*"):
                if f.is_file() and f.suffix not in EXCLUDE_SUFFIX and not f.name.startswith("."):
                    z.write(f, f.relative_to(DATA).as_posix())
                    n += 1
    print(f"Wrote {n} files to {out} ({out.stat().st_size / 2**20:.0f} MB)")
    return out


def import_(src: Path) -> int:
    """Restore a snapshot. A file already present is replaced only if the snapshot's copy is newer."""
    n = 0
    with zipfile.ZipFile(src) as z:
        for info in z.infolist():
            name = Path(info.filename)
            # Only the expected folders, and no path tricks (absolute paths or '..').
            if info.is_dir() or name.is_absolute() or ".." in name.parts or name.parts[0] not in INCLUDE:
                continue
            target = DATA / name
            stamp = date(*info.date_time[:3])
            if target.exists() and date.fromtimestamp(target.stat().st_mtime) >= stamp:
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            with z.open(info) as fsrc, open(target, "wb") as fdst:
                fdst.write(fsrc.read())
            n += 1
    print(f"Restored {n} files into {DATA}")
    return n


if __name__ == "__main__":
    if len(sys.argv) >= 2 and sys.argv[1] == "export":
        export(Path(sys.argv[2]) if len(sys.argv) > 2 else None)
    elif len(sys.argv) == 3 and sys.argv[1] == "import":
        import_(Path(sys.argv[2]))
    else:
        print(__doc__)
        sys.exit(1)
