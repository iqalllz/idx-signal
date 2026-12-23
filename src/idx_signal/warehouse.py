"""DuckDB warehouse: SQL views over the raw Parquet files.

On the laptop, raw files are the source of truth. DuckDB only *reads* them through
views, so the database file holds no data and can be deleted and rebuilt.
"""

from datetime import date
from pathlib import Path

import duckdb
import pandas as pd

from idx_signal import config

# Raw sources whose staging model reads the load_kind column.
_LOAD_KIND_SOURCES = ("prices", "actions")


def connect(path: Path | None = None) -> duckdb.DuckDBPyConnection:
    """Open the warehouse database (default: config.warehouse_path())."""
    db_path = path if path is not None else config.warehouse_path()
    Path(db_path).parent.mkdir(parents=True, exist_ok=True)
    return duckdb.connect(str(db_path))


def _sources_with_files() -> list[str]:
    """Names of source folders under raw/ that contain at least one Parquet file."""
    raw = config.raw_dir()
    if not raw.exists():
        return []
    return sorted(
        d.name for d in raw.iterdir() if d.is_dir() and any(d.glob("*/*.parquet"))
    )


def create_raw_views(con: duckdb.DuckDBPyConnection) -> list[str]:
    """Create (or refresh) one view `raw.<source>` per source that has files.

    - hive_partitioning exposes the `load_date=...` folder as a column.
    - union_by_name lets files with different columns (e.g. after a source
      adds a field) combine instead of failing.
    - CREATE OR REPLACE makes re-running safe.
    Sources without files get no view: DuckDB errors on an empty glob.
    """
    con.execute("CREATE SCHEMA IF NOT EXISTS raw")
    views = []
    for source in _sources_with_files():
        pattern = (config.raw_dir() / source / "*" / "*.parquet").as_posix()
        pattern = pattern.replace("'", "''")  # escape for the SQL string literal
        read = f"""read_parquet(
                '{pattern}',
                hive_partitioning = true,
                union_by_name = true
            )"""
        extra = ""
        if source in _LOAD_KIND_SOURCES:
            # Files written before Phase 3 have no load_kind. The staging models
            # read it, so a view over only such files must still expose it (NULL
            # = 'full' there).
            described = con.execute(f"DESCRIBE SELECT * FROM {read}").fetchall()
            cols = {row[0] for row in described}
            if "load_kind" not in cols:
                extra = ", CAST(NULL AS VARCHAR) AS load_kind"
        con.execute(
            f"CREATE OR REPLACE VIEW raw.{source} AS SELECT *{extra} FROM {read}"
        )
        views.append(f"raw.{source}")
    return views


def ensure_actions_view(con: duckdb.DuckDBPyConnection) -> None:
    """Make sure `raw.actions` exists, as an empty view if no action file exists.

    Prices are saved for every ticker, but an actions file only for tickers that
    had a dividend or split. Before any such file exists, the dbt model
    stg_actions would fail on the missing view, so `idx transform` calls this to
    get an empty one with the right columns. Once real files exist,
    create_raw_views has already made the real view and this does nothing.
    """
    exists = con.execute(
        "SELECT count(*) FROM information_schema.tables "
        "WHERE table_schema = 'raw' AND table_name = 'actions'"
    ).fetchone()[0]
    if exists:
        return
    con.execute(
        """
        CREATE VIEW raw.actions AS
        SELECT
            CAST(NULL AS VARCHAR) AS ticker,
            CAST(NULL AS DATE) AS date,
            CAST(NULL AS DOUBLE) AS dividend,
            CAST(NULL AS DOUBLE) AS split_ratio,
            CAST(NULL AS VARCHAR) AS load_kind,
            CAST(NULL AS DATE) AS load_date,
            CAST(NULL AS TIMESTAMPTZ) AS _loaded_at
        WHERE false
        """
    )


def _view_exists(con: duckdb.DuckDBPyConnection, name: str) -> bool:
    return bool(
        con.execute(
            "SELECT count(*) FROM information_schema.tables "
            "WHERE table_catalog = current_database() "
            "AND table_schema = 'raw' AND table_name = ?",
            [name],
        ).fetchone()[0]
    )


def tickers_with_full_load(
    con: duckdb.DuckDBPyConnection, before: date | None = None
) -> set[str]:
    """Tickers that already have a full-history prices load (local twin of cloud's).

    Files written before Phase 3 have no load_kind; those count as full.
    Empty set if there is no prices view yet.

    `before`: only count loads with load_date earlier than this. A same-day
    re-run passes today's date so a full load made earlier today does not hide
    the ticker's need for one (the re-run replaces today's files).
    """
    if not _view_exists(con, "prices"):
        return set()
    sql = (
        "SELECT DISTINCT ticker FROM raw.prices "
        "WHERE coalesce(load_kind, 'full') = 'full'"
    )
    params = []
    if before is not None:
        sql += " AND CAST(load_date AS DATE) < ?"
        params.append(before)
    return {r[0] for r in con.execute(sql, params).fetchall()}


def recent_closes(
    con: duckdb.DuckDBPyConnection, start: date, before: date | None = None
) -> pd.DataFrame:
    """The closes held from `start` on: ticker, date, close, one row per day.

    The newest load of a day wins. `before` leaves out loads made on that day or
    later, as in the functions around this one.
    """
    if not _view_exists(con, "prices"):
        return pd.DataFrame(columns=["ticker", "date", "close"])
    frame = con.execute(
        """
        SELECT ticker, CAST(date AS DATE) AS date, close
        FROM raw.prices
        WHERE CAST(date AS DATE) >= ? AND CAST(load_date AS DATE) < ?
        QUALIFY row_number() OVER (
            PARTITION BY ticker, CAST(date AS DATE) ORDER BY load_date DESC
        ) = 1
        """,
        [start, before or date.max],
    ).df()
    frame["date"] = frame["date"].dt.date  # as in the frames from Yahoo
    return frame


def latest_ihsg_date(
    con: duckdb.DuckDBPyConnection, before: date | None = None
) -> date | None:
    """Newest IHSG date in raw.prices, or None if nothing is loaded yet.

    `before`: only look at loads with load_date earlier than this. A same-day
    re-run passes its own load_date, because it replaces that whole load: it
    must fetch again every day the first run caught up, not just what came
    after them.
    """
    if not _view_exists(con, "prices"):
        return None
    sql = "SELECT max(CAST(date AS DATE)) FROM raw.prices WHERE ticker = 'IHSG'"
    params = []
    if before is not None:
        sql += " AND CAST(load_date AS DATE) < ?"
        params.append(before)
    return con.execute(sql, params).fetchone()[0]
