"""Writing raw data to disk as Parquet.

Raw is one file per (source, load_date, name); a rerun of the same load_date
replaces that file. Content is minimally reshaped (long format, column names)
plus a load timestamp, but never cleaned or deduplicated, so any later
cleaning (phase 2) can be redone from scratch without re-downloading.
"""

import os
from datetime import UTC, datetime
from pathlib import Path

import pandas as pd

from idx_signal import config


def _raw_path(source: str, partition: str, name: str) -> Path:
    """Build raw/<source>/<partition>/<name>.parquet."""
    return config.raw_dir() / source / partition / f"{name}.parquet"


def write_raw(df: pd.DataFrame, source: str, partition: str, name: str) -> Path:
    """Write df to its raw Parquet file and return the path.

    `partition` is a hive-style folder such as `load_date=2026-12-06`.
    We write to a `.tmp` file first and then os.replace it into place, so a
    crash mid-write can never leave a half-written file that looks valid.
    Re-running the same (source, partition, name) replaces the file, which
    makes reruns idempotent.
    """
    path = _raw_path(source, partition, name)
    path.parent.mkdir(parents=True, exist_ok=True)

    out = df.copy()
    out["_loaded_at"] = datetime.now(UTC)

    tmp = path.with_name(path.name + ".tmp")
    out.to_parquet(tmp, index=False)
    os.replace(tmp, path)
    return path


def raw_exists(source: str, partition: str, name: str) -> bool:
    """True if this raw file was already written (lets callers skip work)."""
    return _raw_path(source, partition, name).exists()


def remove_raw(source: str, partition: str, name: str) -> None:
    """Delete a raw file if present (no error if it is already gone).

    Used when a same-day rerun changes a ticker's mind (full -> daily) so the
    earlier run's file cannot linger next to the new one.
    """
    _raw_path(source, partition, name).unlink(missing_ok=True)
