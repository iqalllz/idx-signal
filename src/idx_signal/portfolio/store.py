"""Read the saved backtest trades and store the simulation next to them.

    backtest.portfolio_results  one row per portfolio, period, amount and limits
    backtest.portfolio_daily    the balance per day, for the main limits

Both carry the `run_id` of the backtest they replay. The report and the dashboard
compare it with the latest backtest and show nothing when it differs.
"""

from datetime import date

import duckdb
import pandas as pd

from idx_signal.backtest.store import replace_tables
from idx_signal.portfolio.run import DAILY, RESULTS

_TYPES = {
    "portfolio": "VARCHAR",
    "period": "VARCHAR",
    "verdict": "VARCHAR",
    "start_date": "DATE",
    "end_date": "DATE",
    "date": "DATE",
    "max_positions": "INTEGER",
    "max_new_per_day": "INTEGER",
    "random_runs": "INTEGER",
    "trades_taken": "INTEGER",
    "start_balance": "BIGINT",
    "is_main": "BOOLEAN",
}  # everything else is a DOUBLE
TABLES = {
    "portfolio_results": {name: _TYPES.get(name, "DOUBLE") for name in RESULTS},
    "portfolio_daily": {name: _TYPES.get(name, "DOUBLE") for name in DAILY},
}


class RunChanged(RuntimeError):
    """A new backtest was saved while the simulation was running."""


def _latest_run(con: duckdb.DuckDBPyConnection) -> tuple[str, date]:
    """The run id and the last day of the latest backtest."""
    row = con.execute(
        "SELECT run_id, data_end FROM backtest.runs ORDER BY run_at DESC LIMIT 1"
    ).fetchone()
    if row is None:
        raise duckdb.CatalogException("backtest.runs is empty")
    return row


def load_trades(con: duckdb.DuckDBPyConnection) -> tuple[str, date, pd.DataFrame]:
    """The latest backtest: its run id, its last day and its trades."""
    run_id, data_end = _latest_run(con)
    trades = con.execute(
        "SELECT * FROM backtest.trades WHERE run_id = ?", [run_id]
    ).df()
    for column in ("entry_signal_date", "entry_date", "exit_date"):
        # DuckDB gives datetime64; the price frames hold datetime.date.
        trades[column] = trades[column].dt.date
    return run_id, data_end, trades


def write_portfolios(
    con: duckdb.DuckDBPyConnection,
    results: pd.DataFrame,
    daily: pd.DataFrame,
    run_id: str,
) -> None:
    """Replace the stored simulation; all or nothing.

    `run_id` is the backtest that was replayed. If a newer one was saved meanwhile,
    RunChanged is raised and the tables stay as they were.
    """

    def still_the_latest(connection, replayed: str) -> None:
        if _latest_run(connection)[0] != replayed:
            raise RunChanged

    replace_tables(
        con,
        TABLES,
        {"portfolio_results": results, "portfolio_daily": daily},
        run_id,
        before_commit=still_the_latest,
    )
