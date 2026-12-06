"""Small made-up raw dataset for the dbt tests.

Eight trading days (2026-01-09 is a made-up holiday) for the IHSG index and
two stocks with splits, plus a ticker with no prices and a delisted-only one.
Later tasks only append to this dataset.
"""

import pandas as pd

from idx_signal import storage, warehouse

DAYS = pd.to_datetime(
    [
        "2026-01-05",
        "2026-01-06",
        "2026-01-07",
        "2026-01-08",
        "2026-01-12",
        "2026-01-13",
        "2026-01-14",
        "2026-01-15",
    ]
)


def _bars(ticker, closes, adj_closes, volumes, flat=()):
    """One price row per day; `flat` days are padding (open = high = low = close)."""
    rows = []
    for day, close, adj, volume in zip(DAYS, closes, adj_closes, volumes, strict=True):
        pad = day in flat
        rows.append(
            {
                "ticker": ticker,
                "date": day,
                "open": close if pad else close - 1,
                "high": close if pad else close + 2,
                "low": close if pad else close - 2,
                "close": close,
                "adj_close": adj,
                "volume": volume,
            }
        )
    return rows


def build_raw_fixture() -> None:
    """Write the raw Parquet files into the current IDX_DATA_DIR and build views."""
    ihsg_close = [7000.0 + 10 * i for i in range(8)]
    ihsg_volume = [
        0 if d == pd.Timestamp("2026-01-07") else 1_000_000_000 for d in DAYS
    ]

    aaaa_close = [100.0 + i for i in range(8)]
    # Dividend on 2026-01-13: adj_close is lower than close before that date.
    aaaa_adj = [
        c * (0.95 if d < pd.Timestamp("2026-01-13") else 1.0)
        for c, d in zip(aaaa_close, DAYS, strict=True)
    ]

    prices = pd.DataFrame(
        _bars("IHSG", ihsg_close, ihsg_close, ihsg_volume)
        + _bars("AAAA", aaaa_close, aaaa_adj, [1000] * 8)
        + _bars(
            "BBBB",
            [200.0] * 8,
            [200.0] * 8,
            [
                0
                if d in (pd.Timestamp("2026-01-12"), pd.Timestamp("2026-01-13"))
                else 500
                for d in DAYS
            ],
            flat=(pd.Timestamp("2026-01-12"), pd.Timestamp("2026-01-13")),
        )
    )
    # Second load of AAAA on 2026-01-05 (different values): must beat the first load.
    prices_reload = pd.DataFrame(
        [
            {
                "ticker": "AAAA",
                "date": pd.Timestamp("2026-01-05"),
                "open": 999.0,
                "high": 999.0,
                "low": 999.0,
                "close": 999.0,
                "adj_close": 999.0 * 0.95,
                "volume": 1000,
            }
        ]
    )

    old_universe = pd.DataFrame(
        {
            "ticker": ["ZZZZ"],
            "name": ["Old Tbk"],
            "sector": [None],
            "board": ["Main"],
            "listing_date": [pd.Timestamp("2000-01-01")],
            "delisted_on": [pd.NaT],
            "source": ["test"],
        }
    )
    universe = pd.DataFrame(
        {
            "ticker": ["AAAA", "BBBB", "CCCC", "DDDD"],
            "name": ["Alpha Tbk", "Beta Tbk", "Gamma Tbk", "Delta Tbk"],
            "sector": [None] * 4,
            "board": ["Main", "Development", "", "Main"],
            "listing_date": pd.to_datetime(
                ["2000-01-01", "2005-06-01", "2010-01-01", "1999-01-01"]
            ),
            "delisted_on": [pd.NaT, pd.NaT, pd.NaT, pd.Timestamp("2025-06-30")],
            "source": ["test"] * 4,
        }
    )

    # yfinance convention: 0.0 means "no event" (no dividend / no split).
    actions = pd.DataFrame(
        {
            "ticker": ["AAAA", "AAAA", "BBBB", "BBBB"],
            "date": pd.to_datetime(
                ["2026-01-08", "2026-01-13", "2026-01-06", "2026-01-14"]
            ),
            "dividend": [0.0, 5.0, 0.0, 0.0],
            "split_ratio": [2.0, 0.0, 0.5, 4.0],
        }
    )

    storage.write_raw(old_universe, "universe", "load_date=2026-12-05", "universe")
    storage.write_raw(universe, "universe", "load_date=2026-12-06", "universe")
    storage.write_raw(prices, "prices", "load_date=2026-12-06", "prices")
    storage.write_raw(prices_reload, "prices", "load_date=2026-12-07", "prices")
    storage.write_raw(actions, "actions", "load_date=2026-12-06", "actions")

    con = warehouse.connect()
    warehouse.create_raw_views(con)
    con.close()
