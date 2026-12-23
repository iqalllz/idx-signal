"""Where the data comes from: a local copy of the tables the pages read.

The stock pages need four queries for each of about 950 stocks. Asked over the
network that takes minutes, so every table is downloaded once into memory, and all
queries run on the copy. It is attached as `idx`, the name every query uses.
"""

import duckdb

# The owner's database on MotherDuck. Not the read-only share the Streamlit app uses: a
# share follows a write only after about five minutes, and the evening job runs this
# right after its last write. The site would then show the day before.
DATABASE = "idx_signal"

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


def open_cloud(token: str) -> duckdb.DuckDBPyConnection:
    """MotherDuck, as the owner. Only ever read from: copy_tables() takes a copy."""
    return duckdb.connect("md:", config={"motherduck_token": token})


def copy_tables(remote, database: str = "idx") -> duckdb.DuckDBPyConnection:
    """The tables of `database`, in memory. One that does not exist yet is left out."""
    existing = {
        f"{schema}.{table}"
        for schema, table in remote.execute(
            "SELECT schema_name, table_name FROM duckdb_tables()"
            " WHERE database_name = $name"
            " UNION SELECT schema_name, view_name FROM duckdb_views()"
            " WHERE database_name = $name",
            {"name": database},
        ).fetchall()
    }
    local = duckdb.connect()
    local.execute("ATTACH ':memory:' AS idx")
    for schema in ("marts", "backtest", "signals"):
        local.execute(f"CREATE SCHEMA idx.{schema}")
    for table, columns in TABLES.items():
        if table not in existing:
            continue
        query = f"SELECT {columns or '*'} FROM {database}.{table}"
        # DuckDB finds the Python variable `rows` by its name in the SQL.
        rows = remote.sql(query).to_arrow_table()  # noqa: F841
        # Sorted by stock, a query for one stock can skip nearly the whole table.
        order = " ORDER BY ticker, date" if table == "marts.fct_daily_price" else ""
        local.execute(f"CREATE TABLE idx.{table} AS SELECT * FROM rows{order}")
    return local
