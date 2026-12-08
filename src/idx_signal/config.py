"""Central settings.

Keeping every tunable value in one place means polite-fetching limits and
paths are easy to find, review and change without hunting through the code.
"""

import os
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

# First day of history we backfill. End date is always "today" in Jakarta.
BACKFILL_START = date(2021, 12, 1)
TZ = "Asia/Jakarta"

# Polite fetching: an honest User-Agent, and pauses between requests so we
# never hammer a source. We never pretend to be a browser.
USER_AGENT = "idx-signal/0.1 (personal research project)"
IDX_MIN_INTERVAL_S = 1.0
YF_BATCH_SIZE = 50
YF_BATCH_PAUSE_S = 2.0
MAX_RETRIES = 3


def data_dir() -> Path:
    """Return the root data directory.

    Read from the environment at call time (not import time) so tests can
    point it at a temporary folder with monkeypatch.setenv.
    The default is `<repo>/data`: this file is <repo>/src/idx_signal/config.py,
    so the repo root is two levels above the package directory.
    """
    override = os.environ.get("IDX_DATA_DIR")
    if override:
        return Path(override)
    return Path(__file__).resolve().parents[2] / "data"


def raw_dir() -> Path:
    """Folder holding raw source data as Parquet files (reshaped, never cleaned)."""
    return data_dir() / "raw"


def warehouse_path() -> Path:
    """Location of the DuckDB database file."""
    return data_dir() / "warehouse.duckdb"


def today_jakarta() -> date:
    """Today's date in Jakarta, not the machine's local date.

    IDX trading days follow Jakarta time; a machine in another timezone (a
    GitHub runner is UTC) could otherwise be a day off around midnight.
    """
    return datetime.now(ZoneInfo(TZ)).date()


# Backtester defaults (phase 4). Kept here so a sensitivity run can change one
# number in one place.
BACKTEST_POSITION_IDR = 10_000_000  # Rp per trade
BACKTEST_MAX_ADV_SHARE = 0.05  # never trade more than 5% of average daily volume
BACKTEST_TIME_STOP_DAYS = 20  # sell after this many trading days if no exit
LOT_SIZE = 100  # IDX trades in lots of 100 shares
