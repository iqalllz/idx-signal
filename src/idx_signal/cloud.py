"""Loading raw Parquet into MotherDuck (the cloud raw layer).

The bootstrap copies the laptop's Parquet up; after that, days fetched by the
GitHub runner exist only here (the runner's files are thrown away), so
MotherDuck raw is the source of truth for them. MotherDuck is cloud DuckDB, so the loader
is plain DuckDB SQL: each (source, load_date) is read from the local Parquet
files and stored as rows of the real table `raw.<source>`. A day is loaded in
one transaction (delete that day, insert it again), so re-running replaces
rather than duplicates, and a failure leaves the previous rows untouched.
Tests point IDX_CLOUD_PATH at a local DuckDB file; nothing runs at import time.
"""

import os
import re
from datetime import date
from pathlib import Path

import duckdb

from idx_signal import config
from idx_signal.warehouse import (
    latest_ihsg_date,
    recent_closes,
    tickers_with_full_load,
)

# The two helpers are re-exported: they work on tables as well as views.
__all__ = [
    "bootstrap",
    "connect",
    "database_path",
    "latest_ihsg_date",
    "load_day",
    "load_partition",
    "recent_closes",
    "recently_active_tickers",
    "tickers_with_full_load",
]

RAW_SOURCES = ("universe", "prices", "actions")
# Only these carry load_kind; Phase 1 files predate it and were all full loads.
_LOAD_KIND_SOURCES = ("prices", "actions")
# Columns that must be DATE in the table (files may hold timestamps or all-null).
_DATE_COLUMNS = {
    "universe": ("listing_date", "delisted_on"),
    "prices": ("date",),
    "actions": ("date",),
}
_DEFAULT_DATABASE = "idx_signal"
# The name is pasted into SQL (CREATE/USE cannot take a parameter), so keep it plain.
_IDENTIFIER = re.compile(r"[A-Za-z0-9_]+")


def database_path() -> str:
    """Where the cloud database lives.

    IDX_CLOUD_PATH wins (tests use a local file); otherwise `md:<name>` with
    the name from MOTHERDUCK_DATABASE (default idx_signal).
    """
    override = os.environ.get("IDX_CLOUD_PATH")
    if override:
        return override
    name = os.environ.get("MOTHERDUCK_DATABASE") or _DEFAULT_DATABASE
    if not _IDENTIFIER.fullmatch(name):
        raise ValueError(
            "MOTHERDUCK_DATABASE must contain only letters, digits and underscores."
        )
    return f"md:{name}"


CONNECT_FAILED_MESSAGE = (
    "Cannot connect to MotherDuck: check MOTHERDUCK_TOKEN and your network."
)


def connect() -> duckdb.DuckDBPyConnection:
    """Open the cloud database, creating it on MotherDuck if needed.

    The token comes from MOTHERDUCK_TOKEN and goes in the connection config,
    never in the path string, so it cannot leak through a path or an error
    message. A missing token fails before any network attempt.
    """
    path = database_path()
    if not path.startswith("md:"):
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        return duckdb.connect(path)
    token = os.environ.get("MOTHERDUCK_TOKEN")
    if not token:
        raise RuntimeError("MOTHERDUCK_TOKEN is not set. See docs/setup/motherduck.md.")
    name = path.removeprefix("md:")
    try:
        con = duckdb.connect("md:", config={"motherduck_token": token})
        # `name` was validated in database_path, so interpolating it is safe.
        con.execute(f"CREATE DATABASE IF NOT EXISTS {name}")
        con.execute(f"USE {name}")
    except duckdb.Error:
        # A fixed message: the driver's text could echo the token or be long.
        raise RuntimeError(CONNECT_FAILED_MESSAGE) from None
    return con


def _partition_dirs(source: str) -> list[Path]:
    """Local load_date=... folders for a source, oldest first."""
    root = config.raw_dir() / source
    return sorted(root.glob("load_date=*")) if root.exists() else []


def _table_exists(con, source: str) -> bool:
    # current_database(): other attached databases may also have a raw schema.
    return bool(
        con.execute(
            "SELECT count(*) FROM information_schema.tables WHERE "
            "table_catalog = current_database() AND table_schema = 'raw' "
            "AND table_name = ?",
            [source],
        ).fetchone()[0]
    )


def _select_sql(con, source: str, files: list[str], load_date: date) -> str:
    """SELECT that turns the day's files into rows shaped for raw.<source>.

    - union_by_name merges files whose columns differ (old vs new files).
    - hive_partitioning is off: the folder name is added as load_date below,
      with a real DATE type, instead of whatever the reader would guess.
    - Date columns are cast explicitly; an all-null delisted_on would
      otherwise be typed as a null/string column.
    - load_kind NULL (or missing in old files) means 'full'.
    """
    # DESCRIBE cannot take bound parameters, so the file list is written into
    # the SQL as escaped string literals (paths come from our own raw folder).
    listing = ", ".join("'" + f.replace("'", "''") + "'" for f in files)
    read = f"read_parquet([{listing}], union_by_name = true, hive_partitioning = false)"
    described = con.execute(f"DESCRIBE SELECT * FROM {read}").fetchall()
    in_files = [r[0] for r in described]
    date_cols = _DATE_COLUMNS[source]
    parts = []
    for col in in_files:
        if col in ("load_date", "load_kind"):
            continue  # load_date comes from the folder; load_kind handled below
        quoted = f'"{col}"'
        if col in date_cols:
            parts.append(f"CAST({quoted} AS DATE) AS {quoted}")
        else:
            parts.append(quoted)
    for col in date_cols:
        if col not in in_files:
            parts.append(f"CAST(NULL AS DATE) AS {col}")
    if source in _LOAD_KIND_SOURCES:
        if "load_kind" in in_files:
            parts.append("coalesce(load_kind, 'full') AS load_kind")
        else:
            parts.append("'full' AS load_kind")
    # isoformat() of a date is digits and dashes only, so it is safe to inline.
    parts.append(f"CAST('{load_date.isoformat()}' AS DATE) AS load_date")
    return f"SELECT {', '.join(parts)} FROM {read}"


def _load_dir(con, source: str, folder: Path, load_date: date) -> int:
    """Load one local partition folder into raw.<source>, replacing that day."""
    files = sorted(p.as_posix() for p in folder.glob("*.parquet"))
    if not files:
        return 0
    select = _select_sql(con, source, files, load_date)
    con.execute("BEGIN")
    try:
        con.execute("CREATE SCHEMA IF NOT EXISTS raw")
        if not _table_exists(con, source):
            con.execute(f"CREATE TABLE raw.{source} AS {select}")
        else:
            have = {
                r[0]
                for r in con.execute(
                    "SELECT column_name FROM information_schema.columns WHERE "
                    "table_catalog = current_database() AND table_schema = 'raw' "
                    "AND table_name = ?",
                    [source],
                ).fetchall()
            }
            # Columns the files have but the table lacks (a source added a field).
            for name, dtype, *_ in con.execute(f"DESCRIBE {select}").fetchall():
                if name not in have:
                    con.execute(f'ALTER TABLE raw.{source} ADD COLUMN "{name}" {dtype}')
            con.execute(f"DELETE FROM raw.{source} WHERE load_date = ?", [load_date])
            con.execute(f"INSERT INTO raw.{source} BY NAME {select}")
        rows = con.execute(
            f"SELECT count(*) FROM raw.{source} WHERE load_date = ?", [load_date]
        ).fetchone()[0]
        con.execute("COMMIT")
    except BaseException:
        con.execute("ROLLBACK")
        raise
    return rows


def load_partition(con, source: str, load_date: date) -> int:
    """Load one source's raw files for `load_date`; return rows loaded."""
    folder = config.raw_dir() / source / f"load_date={load_date.isoformat()}"
    if not folder.exists():
        return 0
    return _load_dir(con, source, folder, load_date)


def load_day(con, load_date: date) -> dict[str, int]:
    """Load every source for one day."""
    return {s: load_partition(con, s, load_date) for s in RAW_SOURCES}


def bootstrap(con) -> dict[str, int]:
    """Load every local partition of every source (one-off backfill of the cloud)."""
    totals = dict.fromkeys(RAW_SOURCES, 0)
    for source in RAW_SOURCES:
        for folder in _partition_dirs(source):
            day = date.fromisoformat(folder.name.removeprefix("load_date="))
            totals[source] += _load_dir(con, source, folder, day)
    return totals


def recently_active_tickers(con) -> set[str]:
    """Stocks that traded on any of the 5 latest trading days (expected_active).

    Empty before the marts exist, which switches the blocking check off on the
    very first run.
    """
    try:
        rows = con.execute(
            """
            select distinct ticker
            from marts.fct_daily_price
            where has_trade
              and ticker != 'IHSG'
              and date in (
                  select date from marts.dim_date order by date desc limit 5
              )
            """
        ).fetchall()
    except duckdb.CatalogException:  # marts schema/tables not built yet
        return set()
    return {r[0] for r in rows}
