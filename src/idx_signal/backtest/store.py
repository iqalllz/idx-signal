"""Store a backtest run in the warehouse (schema `backtest`).

Python writes six plain tables; the dbt models in transform/models/backtest
read them and build the finished marts (fct_backtest_trade and
fct_strategy_performance).

    backtest.runs            one row: run id, time, git commit, data end date,
                             grid sizes per strategy and the coverage counts
    backtest.trades          every out-of-sample trade
    backtest.fold_params     the parameter set chosen per strategy x fold
    backtest.skips           skipped entry signals per strategy x stock x fold
    backtest.chance_baseline pairs that "qualified" by luck, per strategy x repeat
    backtest.rule_gate       one row per strategy: does the whole rule pass the
                             gate (gate.py), and if not, why

Design choices worth knowing:
- Every run REPLACES the previous run's rows (latest run wins). Re-creating
  and inserting happen in ONE transaction, so a failure halfway leaves the previous
  run exactly as it was, and readers never see a half-written run.
- Every table carries the `run_id`, so a row can always be traced to its run.
  The two dbt marts copy it, and `idx backtest-report` compares it with the
  latest `backtest.runs` row, so a mart left over from an older run (dbt
  failed after this write) is refused instead of silently mixed in.
- The table definitions below are the only place that lists columns and types;
  both the CREATE TABLE and the INSERT are generated from them.
- Tables are re-created (CREATE OR REPLACE) on every run, inside the same
  transaction, so a column added in a later version never strands a database
  that still has the old layout.
- The pair qualification flags are NOT stored: dbt recomputes them from the
  trades so the rule is visible in SQL (a test checks it equals
  walkforward.qualify). The rule gate IS stored: it needs random-date runs,
  which only Python can make.
"""

import contextlib
import json
import uuid
from collections.abc import Callable
from datetime import UTC, date, datetime

import duckdb
import pandas as pd

from idx_signal.backtest.strategies import STRATEGIES
from idx_signal.backtest.walkforward import BacktestResult

SCHEMA = "backtest"

# column -> SQL type, per table (run_id is added in front of every table).
TRADES = {
    "strategy": "VARCHAR",
    "fold": "VARCHAR",
    "params_key": "VARCHAR",
    "ticker": "VARCHAR",
    "entry_signal_date": "DATE",
    "entry_date": "DATE",
    "entry_price": "DOUBLE",
    "shares": "BIGINT",
    "exit_signal_date": "DATE",  # NULL when the exit was forced
    "exit_date": "DATE",
    "exit_price": "DOUBLE",
    "exit_reason": "VARCHAR",
    "holding_days": "INTEGER",
    "gross_return": "DOUBLE",
    "net_return": "DOUBLE",
    "entry_idx": "INTEGER",
    "exit_idx": "INTEGER",
}
FOLD_PARAMS = {
    "strategy": "VARCHAR",
    "fold": "VARCHAR",
    "params_key": "VARCHAR",  # NULL when no parameter set was eligible
    "sets_tried": "INTEGER",
    "sets_eligible": "INTEGER",
    "tune_trades": "INTEGER",
    "tune_mean_net": "DOUBLE",
}
SKIPS = {
    "strategy": "VARCHAR",
    "ticker": "VARCHAR",
    "fold": "VARCHAR",
    "ara_no_fill": "INTEGER",
    "liquidity": "INTEGER",
    "zero_lots": "INTEGER",
    "no_trade_day": "INTEGER",
    "overlap": "INTEGER",  # trades dropped: previous fold's position still open
}
CHANCE_BASELINE = {
    "strategy": "VARCHAR",
    "repeat": "INTEGER",
    "pairs_qualified": "INTEGER",
}
RULE_GATE = {
    "strategy": "VARCHAR",
    "on_trial": "BOOLEAN",
    "trades": "INTEGER",
    "signal_days": "INTEGER",
    "win_rate": "DOUBLE",
    "mean_net": "DOUBLE",
    "day_mean_net": "DOUBLE",
    "years_judged": "INTEGER",
    "years_positive": "INTEGER",
    # NULL for a rule that failed before the random runs were needed.
    "random_p99_mean_net": "DOUBLE",
    "random_p99_day_mean_net": "DOUBLE",
    "busiest_days_share": "DOUBLE",
    "passes": "BOOLEAN",
    "fail_reason": "VARCHAR",  # NULL when the rule passes
}
RUNS = {
    "run_at": "TIMESTAMP",
    "git_commit": "VARCHAR",
    "data_end": "DATE",
    "grid_sizes": "VARCHAR",  # JSON text: {"ma_cross": 12, ...}
    "stocks_tested": "INTEGER",
    "delisted_included": "INTEGER",
    "delisted_without_prices": "INTEGER",
    "board_history_unknown": "INTEGER",
}

# The order matters only for the error path: if a later table fails, the
# earlier ones have already been replaced, and the ROLLBACK undoes them.
TABLES = {
    "runs": RUNS,
    "trades": TRADES,
    "fold_params": FOLD_PARAMS,
    "skips": SKIPS,
    "chance_baseline": CHANCE_BASELINE,
    "rule_gate": RULE_GATE,
}


def _create_sql(table: str, columns: dict[str, str]) -> str:
    cols = ", ".join(f"{name} {sql_type}" for name, sql_type in columns.items())
    return f"CREATE OR REPLACE TABLE {SCHEMA}.{table} (run_id VARCHAR, {cols})"


def _select_sql(columns: dict[str, str], source: str) -> str:
    """SELECT list that casts each frame column to the table's type.

    Naming the columns (instead of `SELECT *`) means a frame with a missing
    column fails loudly instead of shifting data into the wrong column.
    Floats go through NaN -> NULL, because pandas uses NaN for "missing" and
    SQL should see NULL.
    """
    parts = []
    for name, sql_type in columns.items():
        if sql_type == "DOUBLE":
            parts.append(
                f"CASE WHEN isnan(CAST({name} AS DOUBLE)) THEN NULL"
                f" ELSE CAST({name} AS DOUBLE) END AS {name}"
            )
        else:
            parts.append(f"CAST({name} AS {sql_type}) AS {name}")
    return f"SELECT ? AS run_id, {', '.join(parts)} FROM {source}"


def grid_sizes() -> dict[str, int]:
    """How many parameter sets each strategy tries (so a reader can judge luck)."""
    return {name: len(cls.grid) for name, cls in STRATEGIES.items()}


def replace_tables(
    con: duckdb.DuckDBPyConnection,
    tables: dict[str, dict[str, str]],
    frames: dict[str, pd.DataFrame],
    run_id: str,
    before_commit: Callable[[duckdb.DuckDBPyConnection, str], None] | None = None,
) -> None:
    """Re-create `tables` (name -> columns and types) from `frames`, all or nothing.

    `before_commit(con, run_id)` runs inside the transaction; if it raises,
    everything is rolled back.
    """
    con.execute(f"CREATE SCHEMA IF NOT EXISTS {SCHEMA}")
    # One transaction for everything: all tables change, or none does.
    con.execute("BEGIN TRANSACTION")
    try:
        for table, columns in tables.items():
            con.execute(_create_sql(table, columns))
            # Register the DataFrame under a temporary name so SQL can read it.
            con.register("_frame", frames[table])
            try:
                con.execute(
                    f"INSERT INTO {SCHEMA}.{table} {_select_sql(columns, '_frame')}",
                    [run_id],
                )
            finally:
                con.unregister("_frame")
        if before_commit is not None:
            before_commit(con, run_id)
        con.execute("COMMIT")
    except BaseException:
        # A dead connection may not roll back; the caller must still see the
        # error that started this, not the rollback's.
        with contextlib.suppress(Exception):
            con.execute("ROLLBACK")
        raise


def write_results(
    con: duckdb.DuckDBPyConnection,
    result: BacktestResult,
    baseline: pd.DataFrame,
    gate: pd.DataFrame,
    *,
    git_commit: str,
    data_end: date,
    before_commit: Callable[[duckdb.DuckDBPyConnection, str], None] | None = None,
) -> str:
    """Replace the stored backtest with this run; return the new run id.

    Qualification is not stored: the dbt model recomputes it from the trades.

    `before_commit(con, run_id)` runs inside the transaction, just before
    COMMIT: whatever it writes (the signals snapshot) lands together with the
    backtest tables, and if it raises, everything is rolled back.
    """
    run_id = str(uuid.uuid4())
    run_row = {
        "run_at": datetime.now(UTC).replace(tzinfo=None),  # TIMESTAMP, UTC
        "git_commit": git_commit,
        "data_end": data_end,
        "grid_sizes": json.dumps(grid_sizes()),
        **{
            key: int(result.coverage[key])
            for key in (
                "stocks_tested",
                "delisted_included",
                "delisted_without_prices",
                "board_history_unknown",
            )
        },
    }
    frames = {
        "runs": pd.DataFrame([run_row]),
        "trades": result.trades,
        "fold_params": result.fold_params,
        "skips": result.skips,
        "chance_baseline": baseline,
        "rule_gate": gate,
    }

    replace_tables(con, TABLES, frames, run_id, before_commit)
    return run_id
