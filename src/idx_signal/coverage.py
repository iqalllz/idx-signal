"""Coverage report: which universe tickers actually have price history?

Delisted companies matter most here. If they have no prices, any later
backtest silently suffers survivorship bias, so we measure it explicitly.
"""

import duckdb
import pandas as pd

# CAST(load_date AS DATE) because DuckDB may infer the hive partition value
# as DATE or as VARCHAR; casting makes the "latest" comparison work either way.
_COVERAGE_SQL = """
WITH latest_universe AS (
    SELECT ticker, delisted_on
    FROM raw.universe
    WHERE CAST(load_date AS DATE) = (
        SELECT MAX(CAST(load_date AS DATE)) FROM raw.universe
    )
),
-- COUNT(DISTINCT date): the same day can sit under several load_dates until
-- phase 2 deduplicates, and it must still count once.
price_stats AS (
    SELECT
        ticker,
        MIN(date) AS first_price_date,
        MAX(date) AS last_price_date,
        COUNT(DISTINCT date) AS price_rows
    FROM raw.prices
    GROUP BY ticker
)
SELECT
    u.ticker,
    u.delisted_on,
    p.first_price_date,
    p.last_price_date,
    COALESCE(p.price_rows, 0) AS price_rows,
    COALESCE(p.price_rows, 0) > 0 AS has_prices
FROM latest_universe AS u
LEFT JOIN price_stats AS p ON p.ticker = u.ticker
ORDER BY u.ticker
"""

# Stand-in so the report SQL works before any prices exist.
_EMPTY_PRICES_SQL = """
CREATE OR REPLACE VIEW raw.prices AS
SELECT
    CAST(NULL AS VARCHAR) AS ticker,
    CAST(NULL AS DATE)    AS date
WHERE false
"""


def coverage_report(con: duckdb.DuckDBPyConnection) -> pd.DataFrame:
    """One row per ticker in the latest universe, with its price coverage.

    If no prices were collected yet, raw.prices has no view; we then report
    every ticker as having no prices instead of failing.
    """
    if not _view_exists(con, "prices"):
        con.execute(_EMPTY_PRICES_SQL)
    return con.execute(_COVERAGE_SQL).df()


def _view_exists(con: duckdb.DuckDBPyConnection, name: str) -> bool:
    found = con.execute(
        "SELECT COUNT(*) FROM information_schema.tables "
        "WHERE table_schema = 'raw' AND table_name = ?",
        [name],
    ).fetchone()
    return found[0] > 0


def summary(report: pd.DataFrame) -> dict:
    """Headline counts, including how many delisted tickers have prices."""
    delisted = report["delisted_on"].notna()
    has_prices = report["has_prices"].astype(bool)
    return {
        "tickers": len(report),
        "with_prices": int(has_prices.sum()),
        "delisted": int(delisted.sum()),
        "delisted_with_prices": int((delisted & has_prices).sum()),
    }
