"""Safe Parquet writes/reads for files that other threads or processes may read at the same time.

Writes go to a temporary file in the same folder and are swapped in with os.replace, so a reader only
ever sees the old complete file or the new complete file, never a half-written one. On Windows the swap
can briefly fail while another process has the file open, so it is retried.
"""
from __future__ import annotations

import os
import tempfile
import time
from pathlib import Path

import pandas as pd


def write_parquet_atomic(df: pd.DataFrame, path: Path, retries: int = 20, **kwargs) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    os.close(fd)
    try:
        df.to_parquet(tmp, **kwargs)
        for attempt in range(retries):
            try:
                os.replace(tmp, path)
                return
            except PermissionError:  # a reader has it open (Windows); try again shortly
                time.sleep(0.1 * (attempt + 1))
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def read_parquet_retry(path: Path, retries: int = 5, **kwargs) -> pd.DataFrame:
    last = None
    for attempt in range(retries):
        try:
            return pd.read_parquet(path, **kwargs)
        except (OSError, ValueError) as e:  # pyarrow.ArrowInvalid subclasses ValueError
            last = e
            time.sleep(0.2 * (attempt + 1))
    raise last
