"""Where the data comes from: a local copy of the tables the pages read.

The stock pages need four queries for each of about 950 stocks. Asked over the
network that takes minutes, so every table is downloaded once into memory, and all
queries run on the copy. It is attached as `idx`, the name every query uses.
"""

import duckdb

# What the attached share must be (see docs/setup/dashboard.md).
SHARE_PATH = "_share/idx_signal_dashboard/"

# None = every column. The price table is large, so only what the pages read. The
# digests hold the text that was sent; the pages need only its day.
TABLES: dict[str, str | None] = {
    "marts.dim_company": None,
    "marts.fct_daily_price": (
        "ticker, date, is_index, has_trade, open_traded, high_traded, low_traded,"
        " close_traded, volume, adj_high, adj_close, return_1d"
    ),
    "marts.fct_signal": None,
    "marts.fct_trial_signal": None,
    "marts.fct_strategy_performance": None,
    "marts.fct_backtest_trade": None,
    "backtest.runs": None,
    "backtest.fold_params": None,
    "backtest.chance_baseline": None,
    "backtest.rule_gate": None,
    "backtest.portfolio_results": None,
    "backtest.portfolio_daily": None,
    "signals.digests": "trading_date, late",
    "signals.trial_snapshot_runs": None,
}


def open_file(path: str) -> duckdb.DuckDBPyConnection:
    """A DuckDB file, read-only. It is fast enough without a copy."""
    con = duckdb.connect()
    quoted = path.replace("'", "''")
    con.execute(f"ATTACH '{quoted}' AS idx (READ_ONLY)")
    return con


def open_share(token: str) -> duckdb.DuckDBPyConnection:
    """MotherDuck, reading the dashboard's read-only share.

    MotherDuck remembers the shares an account has attached, so `idx` is already
    there. Anything else under that name is refused instead of read.
    """
    con = duckdb.connect("md:", config={"motherduck_token": token})
    row = con.execute(
        "SELECT path FROM duckdb_databases() WHERE database_name = 'idx'"
    ).fetchone()
    if row is None or not (row[0] or "").startswith(SHARE_PATH):
        raise RuntimeError("The dashboard share is not attached as idx.")
    return con


def copy_tables(remote, target: str = ":memory:") -> duckdb.DuckDBPyConnection:
    """The tables of `remote`, in memory. One that does not exist yet is left out."""
    existing = {
        f"{schema}.{table}"
        for schema, table in remote.execute(
            "SELECT schema_name, table_name FROM duckdb_tables()"
            " WHERE database_name = 'idx'"
            " UNION SELECT schema_name, view_name FROM duckdb_views()"
            " WHERE database_name = 'idx'"
        ).fetchall()
    }
    local = duckdb.connect()
    local.execute(f"ATTACH '{target}' AS idx")
    for schema in ("marts", "backtest", "signals"):
        local.execute(f"CREATE SCHEMA idx.{schema}")
    for table, columns in TABLES.items():
        if table not in existing:
            continue
        # DuckDB finds the Python variable `rows` by its name in the SQL.
        rows = remote.sql(f"SELECT {columns or '*'} FROM idx.{table}").to_arrow_table()  # noqa: F841
        # Sorted by stock, a query for one stock can skip nearly the whole table.
        order = " ORDER BY ticker, date" if table == "marts.fct_daily_price" else ""
        local.execute(f"CREATE TABLE idx.{table} AS SELECT * FROM rows{order}")
    return local
