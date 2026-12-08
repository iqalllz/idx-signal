"""Small made-up raw dataset for the dbt tests.

Eight trading days (2026-01-09 is a made-up holiday) for the IHSG index and
four stocks with splits (AAAA, BBBB, and EEEE/FFFF with ratios that are not
exact in binary floating point: 20 and 5/3), plus a ticker with no prices and a
delisted-only one. Later tasks only append to this dataset.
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


def build_raw_fixture(with_actions: bool = True) -> None:
    """Write the raw Parquet files into the current IDX_DATA_DIR and build views.

    with_actions=False writes no actions file at all, like a real run where no
    ticker has any corporate action yet.
    """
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
        # EEEE: 20:1 split on 2026-01-13. Yahoo shows the older prices divided by 20
        # (640 = 12,800 / 20) and volume multiplied by 20 (29,400 = 1,470 x 20).
        + _bars(
            "EEEE",
            [640.0] * 5 + [640.0, 645.0, 650.0],
            [640.0] * 5 + [640.0, 645.0, 650.0],
            [29400] * 5 + [1470] * 3,
        )
        # FFFF: 5-for-3 split on 2026-01-13 (ratio 1.6666...). Older Yahoo prices
        # are 300 (500 / 1.667). After the split, 301 is off the Rp2 tick grid.
        + _bars(
            "FFFF",
            [300.0] * 5 + [300.0, 301.0, 302.0],
            [300.0] * 5 + [300.0, 301.0, 302.0],
            [1000] * 5 + [600] * 3,
        )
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
    # Second load of AAAA on 2026-12-07: a full re-download (no load_kind column,
    # so it counts as 'full'). Only 2026-01-05 differs (999): it must beat the first
    # load, and the other seven days must survive the "newest full load" rule.
    prices_reload = pd.DataFrame(_bars("AAAA", aaaa_close, aaaa_adj, [1000] * 8))
    prices_reload.loc[0, ["open", "high", "low", "close"]] = 999.0
    prices_reload.loc[0, "adj_close"] = 999.0 * 0.95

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
            "ticker": [
                "AAAA",
                "BBBB",
                "CCCC",
                "DDDD",
                "EEEE",
                "FFFF",
                "GGGG",
                "HHHH",
                "IIII",
            ],
            "name": [
                "Alpha Tbk",
                "Beta Tbk",
                "Gamma Tbk",
                "Delta Tbk",
                "Epsilon Tbk",
                "Phi Tbk",
                "Gimel Tbk",
                "Heta Tbk",
                "Iota Tbk",
            ],
            "sector": [None] * 9,
            "board": ["Main", "Development", "", "Main", "Main", "Main"]
            + ["Main", "Main", "Akselerasi"],
            "listing_date": pd.to_datetime(
                [
                    "2000-01-01",
                    "2005-06-01",
                    "2010-01-01",
                    "1999-01-01",
                    "2001-01-01",
                    "2002-01-01",
                    "2003-01-01",
                    "2004-01-01",
                    "2005-01-01",
                ]
            ),
            "delisted_on": [pd.NaT] * 3 + [pd.Timestamp("2025-06-30")] + [pd.NaT] * 5,
            "source": ["test"] * 9,
        }
    )

    # yfinance convention: 0.0 means "no event" (no dividend / no split).
    actions = pd.DataFrame(
        {
            "ticker": ["AAAA", "AAAA", "BBBB", "BBBB", "EEEE", "FFFF"],
            "date": pd.to_datetime(
                [
                    "2026-01-08",
                    "2026-01-13",
                    "2026-01-06",
                    "2026-01-14",
                    "2026-01-13",
                    "2026-01-13",
                ]
            ),
            "dividend": [0.0, 5.0, 0.0, 0.0, 0.0, 0.0],
            "split_ratio": [2.0, 0.0, 0.5, 4.0, 20.0, 5 / 3],
        }
    )

    # Phase 3: full + daily stitching. Daily loads carry load_kind='daily'.
    def _simple(ticker, days, closes, kind=None):
        frame = pd.DataFrame(
            {
                "ticker": ticker,
                "date": pd.to_datetime(days),
                "open": closes,
                "high": closes,
                "low": closes,
                "close": closes,
                "adj_close": closes,
                "volume": 1000,
            }
        )
        if kind:
            frame["load_kind"] = kind
        return frame

    jan = ["2026-01-05", "2026-01-06", "2026-01-07", "2026-01-08"]
    # GGGG: a full load, then a daily load that repeats 01-08 (with a corrected 99 that
    # must WIN: base_end itself is overridden by the newest load) and adds 01-12 (kept).
    storage.write_raw(
        _simple("GGGG", jan, [50.0, 51.0, 52.0, 53.0], "full"),
        "prices",
        "load_date=2026-12-06",
        "GGGG",
    )
    storage.write_raw(
        _simple("GGGG", ["2026-01-08", "2026-01-12"], [99.0, 54.0], "daily"),
        "prices",
        "load_date=2026-12-08",
        "GGGG",
    )
    # HHHH: a newer full load replaces the older one entirely (a split re-adjusted
    # the history: 10 became 5).
    storage.write_raw(
        _simple("HHHH", jan, [10.0] * 4, "full"),
        "prices",
        "load_date=2026-12-06",
        "HHHH",
    )
    storage.write_raw(
        _simple("HHHH", jan + ["2026-01-12"], [5.0] * 5, "full"),
        "prices",
        "load_date=2026-12-09",
        "HHHH",
    )
    # IIII: only a daily load (no full base) is kept as is.
    storage.write_raw(
        _simple("IIII", ["2026-01-12"], [7.0], "daily"),
        "prices",
        "load_date=2026-12-08",
        "IIII",
    )
    storage.write_raw(old_universe, "universe", "load_date=2026-12-05", "universe")
    storage.write_raw(universe, "universe", "load_date=2026-12-06", "universe")
    storage.write_raw(prices, "prices", "load_date=2026-12-06", "prices")
    storage.write_raw(prices_reload, "prices", "load_date=2026-12-07", "prices")
    if with_actions:
        storage.write_raw(actions, "actions", "load_date=2026-12-06", "actions")
        # AAAA's 12-07 reload is a full download, so it carries AAAA's whole action
        # history too (the newest full load is the only source for its actions).
        storage.write_raw(
            actions[actions["ticker"] == "AAAA"],
            "actions",
            "load_date=2026-12-07",
            "actions",
        )

    con = warehouse.connect()
    warehouse.create_raw_views(con)
    con.close()
