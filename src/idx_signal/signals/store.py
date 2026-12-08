"""The warehouse schema `signals`: what the daily digest knew and said.

    signals.snapshots  qualified pairs per backtest data_end (append-only;
                       one data_end may be replaced while no digest used it)
    signals.decisions  every entry/exit flag a digest sent, frozen at send time
    signals.digests    the exact text of each digest, for `--resend`
    signals.positions  open and recently closed positions; replaced in full
                       (its columns belong to the position tracker, so it is
                       created from the frame it is given, not listed here)

Like backtest/store.py, the column lists below are the only place that names
columns and types; CREATE TABLE and INSERT are both generated from them.
"""

import contextlib
from datetime import UTC, date, datetime

import duckdb
import pandas as pd

SCHEMA = "signals"

SNAPSHOTS = {
    "data_end": "DATE",
    "run_id": "VARCHAR",
    "created_at": "TIMESTAMP",
    "strategy": "VARCHAR",
    "params_key": "VARCHAR",
    "params_json": "VARCHAR",
    "ticker": "VARCHAR",
    "oos_trades": "INTEGER",
    "win_rate": "DOUBLE",
    "mean_net": "DOUBLE",
}
DECISIONS = {
    "trading_date": "DATE",
    "strategy": "VARCHAR",
    "ticker": "VARCHAR",
    "kind": "VARCHAR",  # 'entry' or 'exit'
    "snapshot_data_end": "DATE",
    "logged_at": "TIMESTAMP",
}
DIGESTS = {
    "trading_date": "DATE",
    "sent_at": "TIMESTAMP",
    "message_count": "INTEGER",
    "late": "BOOLEAN",
    "text": "VARCHAR",  # exactly what was sent
}
TABLES = {"snapshots": SNAPSHOTS, "decisions": DECISIONS, "digests": DIGESTS}


def _now() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)  # TIMESTAMP columns hold UTC


def ensure_tables(con: duckdb.DuckDBPyConnection) -> None:
    """Create the schema and the three append-only tables if missing.

    Safe inside an open transaction: CREATE ... IF NOT EXISTS is ordinary DDL
    in DuckDB, and it rolls back with everything else.
    """
    con.execute(f"CREATE SCHEMA IF NOT EXISTS {SCHEMA}")
    for table, columns in TABLES.items():
        cols = ", ".join(f"{name} {sql_type}" for name, sql_type in columns.items())
        con.execute(f"CREATE TABLE IF NOT EXISTS {SCHEMA}.{table} ({cols})")


def _insert(con, table: str, frame: pd.DataFrame, extra: dict) -> None:
    """INSERT `frame` into `table`; `extra` supplies the columns it lacks.

    Columns are named explicitly, so a frame missing one fails loudly instead
    of shifting data into the wrong column.
    """
    columns = TABLES[table]
    parts = []
    params = []
    for name, sql_type in columns.items():
        if name in extra:
            parts.append(f"CAST(? AS {sql_type})")
            params.append(extra[name])
        else:
            parts.append(f"CAST(f.{name} AS {sql_type})")
    con.register("_frame", frame)
    try:
        con.execute(
            f"INSERT INTO {SCHEMA}.{table} SELECT {', '.join(parts)} FROM _frame f",
            params,
        )
    finally:
        con.unregister("_frame")


def write_snapshot(
    con: duckdb.DuckDBPyConnection,
    snapshot: pd.DataFrame,
    run_id: str,
    *,
    data_end: date | None = None,
) -> bool:
    """Store `snapshot`; False (and nothing written) if a digest already used it.

    Runs inside the caller's transaction: no BEGIN/COMMIT here, so a backtest
    can write its tables and its snapshot as one unit.

    A snapshot with the same data_end is replaced (a re-run on the same data),
    except once a digest for a later day exists: that digest was built from
    the old rows, and they must stay as the record of what it knew.

    `data_end` is read from the rows; pass it when the snapshot may be empty
    (a run where nothing qualified still replaces the older rows).
    """
    ensure_tables(con)
    if data_end is None:
        if snapshot.empty:
            raise ValueError("an empty snapshot needs an explicit data_end")
        data_end = snapshot["data_end"].iloc[0]

    exists = con.execute(
        f"SELECT count(*) FROM {SCHEMA}.snapshots WHERE data_end = ?", [data_end]
    ).fetchone()[0]
    used = con.execute(
        f"SELECT count(*) FROM {SCHEMA}.digests WHERE trading_date > ?", [data_end]
    ).fetchone()[0]
    if exists and used:
        return False

    con.execute(f"DELETE FROM {SCHEMA}.snapshots WHERE data_end = ?", [data_end])
    _insert(con, "snapshots", snapshot, {"run_id": run_id, "created_at": _now()})
    return True


def record_digest(
    con: duckdb.DuckDBPyConnection,
    trading_date: date,
    decisions: pd.DataFrame,
    text: str,
    message_count: int,
    late: bool,
) -> None:
    """Log one sent digest and its decisions, together or not at all."""
    ensure_tables(con)
    now = _now()
    con.execute("BEGIN TRANSACTION")
    try:
        digest = pd.DataFrame(
            {
                "trading_date": [trading_date],
                "sent_at": [now],
                "message_count": [message_count],
                "late": [late],
                "text": [text],
            }
        )
        _insert(con, "digests", digest, {})
        _insert(con, "decisions", decisions, {"logged_at": now})
        con.execute("COMMIT")
    except BaseException:
        with contextlib.suppress(Exception):
            con.execute("ROLLBACK")
        raise


def write_positions(
    con: duckdb.DuckDBPyConnection,
    positions: pd.DataFrame,
    types: dict[str, str] | None = None,
) -> None:
    """Replace signals.positions with `positions`, in one transaction.

    `types` ({column: SQL type}) fixes the table's columns and types; without
    it the table takes whatever types DuckDB reads from the frame.
    """
    con.execute(f"CREATE SCHEMA IF NOT EXISTS {SCHEMA}")
    con.register("_positions", positions)
    con.execute("BEGIN TRANSACTION")
    try:
        if types is None:
            con.execute(
                f"CREATE OR REPLACE TABLE {SCHEMA}.positions AS "
                "SELECT * FROM _positions"
            )
        else:
            cols = ", ".join(f"{name} {sql_type}" for name, sql_type in types.items())
            names = ", ".join(types)
            con.execute(f"CREATE OR REPLACE TABLE {SCHEMA}.positions ({cols})")
            # Columns named on both sides, so the order in the frame is free.
            con.execute(
                f"INSERT INTO {SCHEMA}.positions ({names}) "
                f"SELECT {names} FROM _positions"
            )
        con.execute("COMMIT")
    except BaseException:
        with contextlib.suppress(Exception):
            con.execute("ROLLBACK")
        raise
    finally:
        con.unregister("_positions")


def _read(con: duckdb.DuckDBPyConnection, table: str) -> pd.DataFrame:
    ensure_tables(con)
    return con.execute(f"SELECT * FROM {SCHEMA}.{table}").df()


def read_snapshots(con: duckdb.DuckDBPyConnection) -> pd.DataFrame:
    return _read(con, "snapshots")


def read_decisions(con: duckdb.DuckDBPyConnection) -> pd.DataFrame:
    return _read(con, "decisions")


def read_digests(con: duckdb.DuckDBPyConnection) -> pd.DataFrame:
    return _read(con, "digests")
