"""Small made-up raw dataset for dbt tests (placeholder; Task 2 fills it out)."""

import pandas as pd

from idx_signal import storage, warehouse


def build_raw_fixture(load_date: str = "2026-12-06") -> None:
    """Write tiny raw Parquet files into the current IDX_DATA_DIR and build views."""
    part = f"load_date={load_date}"
    universe = pd.DataFrame(
        {
            "ticker": ["AAAA"],
            "name": ["Alpha Tbk"],
            "sector": ["Finance"],
            "board": ["Main"],
            "listing_date": [pd.Timestamp("2000-01-01")],
            "delisted_on": [pd.NaT],
            "source": ["test"],
        }
    )
    dates = pd.to_datetime(["2026-12-03", "2026-12-04"])
    prices = pd.concat(
        [
            pd.DataFrame(
                {
                    "ticker": t,
                    "date": dates,
                    "open": 100.0,
                    "high": 101.0,
                    "low": 99.0,
                    "close": 100.0,
                    "adj_close": 100.0,
                    "volume": 1000,
                }
            )
            for t in ["IHSG", "AAAA"]
        ]
    )
    actions = pd.DataFrame(
        {
            "ticker": ["AAAA"],
            "date": [pd.Timestamp("2026-12-03")],
            "dividend": [0.0],
            "split_ratio": [1.0],
        }
    )
    storage.write_raw(universe, "universe", part, "universe")
    storage.write_raw(prices, "prices", part, "prices")
    storage.write_raw(actions, "actions", part, "actions")

    con = warehouse.connect()
    warehouse.create_raw_views(con)
    con.close()
