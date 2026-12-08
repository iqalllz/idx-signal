"""Read the dbt marts into pandas for the backtest engine.

The engine works on one DataFrame per stock, so this module runs one SQL query
and splits the result by ticker. Functions take an already-open DuckDB
connection (local file in dev, MotherDuck in prod); they never connect
themselves, so the same code runs against either.

Tables live in a schema literally named `marts` (see the dbt
generate_schema_name macro), in both dev and prod.

Three choices worth knowing:
- Dates come back as datetime.date values. DuckDB returns DATE columns as
  numpy datetime64, which cannot be compared with datetime.date (the rules
  table and the engine use datetime.date), so they are converted here, once.
- IHSG (the index) is never tradable, so load_prices leaves it out; it is
  available separately through load_ihsg as a benchmark.
- adv20 (average daily value traded over 20 days) is used to cap order sizes.
  It includes the current row and the 19 before it, never later rows, so it
  cannot look into the future.
"""

import pandas as pd

_PRICE_COLUMNS = [
    "date",
    "trading_day_index",
    "open_traded",
    "close_traded",
    "adj_open",
    "adj_high",
    "adj_low",
    "adj_close",
    "volume",
    "value_traded",
    "has_trade",
]

# Rows needed before adv20 is defined. Fewer rows would give a noisy average.
_ADV_WINDOW = 20


def load_prices(con) -> dict[str, pd.DataFrame]:
    """One frame per stock ticker (IHSG excluded), sorted by date, index 0..n-1."""
    df = con.execute(
        f"""
        SELECT ticker, {", ".join(_PRICE_COLUMNS)}
        FROM marts.fct_daily_price
        WHERE NOT is_index
        ORDER BY ticker, date
        """
    ).df()
    df["date"] = df["date"].dt.date  # datetime64 -> datetime.date
    frames = {}
    for ticker, group in df.groupby("ticker", sort=True):
        frame = group.drop(columns="ticker").reset_index(drop=True)
        # rolling() looks only backwards: the window ends at the current row.
        # min_periods = window means NaN until 20 rows exist.
        frame["adv20"] = (
            frame["value_traded"].rolling(_ADV_WINDOW, min_periods=_ADV_WINDOW).mean()
        )
        frames[str(ticker)] = frame
    return frames


def load_ihsg(con) -> pd.DataFrame:
    """The IHSG index close by date; used as the benchmark, never traded."""
    df = con.execute(
        """
        SELECT date, adj_close
        FROM marts.fct_daily_price
        WHERE is_index
        ORDER BY date
        """
    ).df()
    df["date"] = df["date"].dt.date  # datetime64 -> datetime.date
    return df


def load_companies(con) -> pd.DataFrame:
    """Company flags the universe filter needs.

    board_history_unknown: dim_company only knows the *current* board, not past
    ones. A stock now on Akselerasi or Pemantauan Khusus may have been on a
    different board earlier, so we flag it rather than trust the label.
    """
    df = con.execute(
        """
        SELECT ticker, board, is_delisted, has_prices
        FROM marts.dim_company
        ORDER BY ticker
        """
    ).df()
    df["board_history_unknown"] = df["board"].isin(["Akselerasi", "Pemantauan Khusus"])
    return df
