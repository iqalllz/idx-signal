"""The warehouse schema `signals`: what the daily digest knew and said.

    signals.snapshots      qualified pairs per backtest data_end (append-only;
                           one data_end may be replaced while no digest used it)
    signals.snapshot_runs  one row per snapshot written, even an empty one
                           (no pair qualified): it still ends the window of
                           the snapshot before it
    signals.decisions      every entry and rule-exit flag a digest sent,
                           frozen at send time
    signals.digests        the exact text of each digest, for `--resend`
    signals.trial_*        the same record for rules followed silently: trial_days
                           (trading_date, logged_at) stands in for digests, since
                           nothing is sent; see trial.py
    signals.positions      open and recently closed positions; replaced in
                           full (its columns belong to the position tracker,
                           so it is created from the frame it is given, not
                           listed here)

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
SNAPSHOT_RUNS = {
    "data_end": "DATE",
    "run_id": "VARCHAR",
    "created_at": "TIMESTAMP",
    "pairs": "INTEGER",  # rows written to signals.snapshots; may be 0
}
DECISIONS = {
    "trading_date": "DATE",
    "strategy": "VARCHAR",
    "ticker": "VARCHAR",
    "kind": "VARCHAR",  # 'entry' or 'exit' (rule exits only, not time stops)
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
TRIAL_DAYS = {
    "trading_date": "DATE",
    "logged_at": "TIMESTAMP",
}
TABLES = {
    "snapshots": SNAPSHOTS,
    "snapshot_runs": SNAPSHOT_RUNS,
    "decisions": DECISIONS,
    "digests": DIGESTS,
    "trial_snapshots": SNAPSHOTS,
    "trial_snapshot_runs": SNAPSHOT_RUNS,
    "trial_decisions": DECISIONS,
    "trial_days": TRIAL_DAYS,
}


def _table(name: str, trial: bool) -> str:
    """The live table, or its twin for rules on trial."""
    return f"trial_{name}" if trial else name


def _now() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)  # TIMESTAMP columns hold UTC


@contextlib.contextmanager
def _transaction(con: duckdb.DuckDBPyConnection):
    """COMMIT when the block succeeds; ROLLBACK and re-raise when it fails."""
    con.execute("BEGIN TRANSACTION")
    try:
        yield
        con.execute("COMMIT")
    except BaseException:
        # A dead connection may not roll back; the first error must survive.
        with contextlib.suppress(Exception):
            con.execute("ROLLBACK")
        raise


def ensure_tables(con: duckdb.DuckDBPyConnection) -> None:
    """Create the schema and the append-only tables if missing.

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
    trial: bool = False,
) -> bool:
    """Store `snapshot` and its run row; False (nothing written) if too late.

    Runs inside the caller's transaction: no BEGIN/COMMIT here, so a backtest
    can write its tables and its snapshot as one unit.

    Refused once a digest for a day after `data_end` was sent. That digest
    was built without this snapshot; writing it now would rewrite the past,
    whether it replaces older rows of the same data_end or is a new one
    (it would own days the digest already covered). Otherwise a snapshot
    with the same data_end is replaced (a re-run on the same data).

    The run row (signals.snapshot_runs) is written even for an empty
    snapshot: a newer run where nothing qualified still ends the window of
    the snapshot before it, so that one stops opening positions.

    `data_end` is read from the rows; pass it when the snapshot may be empty.
    With `trial`, the trial tables are used, and a logged trial day takes the
    place of a sent digest. The two never refuse each other.
    """
    ensure_tables(con)
    if data_end is None:
        if snapshot.empty:
            raise ValueError("an empty snapshot needs an explicit data_end")
        data_end = snapshot["data_end"].iloc[0]

    used = con.execute(
        f"SELECT count(*) FROM {SCHEMA}.{'trial_days' if trial else 'digests'}"
        " WHERE trading_date > ?",
        [data_end],
    ).fetchone()[0]
    if used:
        return False

    now = _now()
    rows, runs = _table("snapshots", trial), _table("snapshot_runs", trial)
    for table in (rows, runs):
        con.execute(f"DELETE FROM {SCHEMA}.{table} WHERE data_end = ?", [data_end])
    _insert(con, rows, snapshot, {"run_id": run_id, "created_at": now})
    run = pd.DataFrame({"data_end": [data_end], "pairs": [len(snapshot)]})
    _insert(con, runs, run, {"run_id": run_id, "created_at": now})
    return True


def clear_snapshots(con: duckdb.DuckDBPyConnection) -> bool:
    """Delete every snapshot and run row; False (nothing deleted) once any
    digest was sent.

    The hand reset before go-live: a snapshot bootstrapped long before the
    first digest would make the first run catch up (one LATE digest per day)
    from its old data_end. While no digest exists nothing has been built
    from the snapshots yet, so they can go. Runs inside the caller's
    transaction, like write_snapshot.
    """
    ensure_tables(con)
    if con.execute(f"SELECT count(*) FROM {SCHEMA}.digests").fetchone()[0]:
        return False
    for table in ("snapshots", "snapshot_runs"):
        con.execute(f"DELETE FROM {SCHEMA}.{table}")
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
    with _transaction(con):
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


def record_trial_day(
    con: duckdb.DuckDBPyConnection, trading_date: date, decisions: pd.DataFrame
) -> None:
    """Log one followed trading day and its decisions, together or not at all."""
    ensure_tables(con)
    now = _now()
    with _transaction(con):
        day = pd.DataFrame({"trading_date": [trading_date]})
        _insert(con, "trial_days", day, {"logged_at": now})
        _insert(con, "trial_decisions", decisions, {"logged_at": now})


def write_positions(
    con: duckdb.DuckDBPyConnection,
    positions: pd.DataFrame,
    types: dict[str, str] | None = None,
    *,
    trial: bool = False,
) -> None:
    """Replace signals.positions with `positions`, in one transaction
    (signals.trial_positions with `trial`).

    `types` ({column: SQL type}) fixes the table's columns and types; without
    it the table takes whatever types DuckDB reads from the frame.
    """
    table = f"{SCHEMA}.{_table('positions', trial)}"
    con.execute(f"CREATE SCHEMA IF NOT EXISTS {SCHEMA}")
    con.register("_positions", positions)
    try:
        with _transaction(con):
            if types is None:
                con.execute(
                    f"CREATE OR REPLACE TABLE {table} AS SELECT * FROM _positions"
                )
            else:
                cols = ", ".join(f"{name} {kind}" for name, kind in types.items())
                names = ", ".join(types)
                con.execute(f"CREATE OR REPLACE TABLE {table} ({cols})")
                # Columns named on both sides, so the order in the frame is free.
                con.execute(
                    f"INSERT INTO {table} ({names}) SELECT {names} FROM _positions"
                )
    finally:
        con.unregister("_positions")


def _read(con: duckdb.DuckDBPyConnection, table: str) -> pd.DataFrame:
    ensure_tables(con)
    return con.execute(f"SELECT * FROM {SCHEMA}.{table}").df()


def read_snapshots(
    con: duckdb.DuckDBPyConnection, *, trial: bool = False
) -> pd.DataFrame:
    return _read(con, _table("snapshots", trial))


def read_snapshot_runs(
    con: duckdb.DuckDBPyConnection, *, trial: bool = False
) -> pd.DataFrame:
    """Every snapshot run, oldest first (columns of SNAPSHOT_RUNS).

    Snapshots written before snapshot_runs existed have no run row; their
    data_end still counts, read from the snapshot rows themselves.
    """
    ensure_tables(con)
    rows, runs = _table("snapshots", trial), _table("snapshot_runs", trial)
    return con.execute(
        f"""
        SELECT data_end, run_id, created_at, pairs FROM {SCHEMA}.{runs}
        UNION ALL
        SELECT data_end, min(run_id), min(created_at), count(*)::INTEGER
        FROM {SCHEMA}.{rows}
        WHERE data_end NOT IN (SELECT data_end FROM {SCHEMA}.{runs})
        GROUP BY data_end
        ORDER BY data_end
        """
    ).df()


def read_decisions(
    con: duckdb.DuckDBPyConnection, *, trial: bool = False
) -> pd.DataFrame:
    return _read(con, _table("decisions", trial))


def read_trial_days(con: duckdb.DuckDBPyConnection) -> pd.DataFrame:
    return _read(con, "trial_days")


def read_digests(con: duckdb.DuckDBPyConnection) -> pd.DataFrame:
    return _read(con, "digests")
