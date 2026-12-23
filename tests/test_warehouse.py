from datetime import date

import pandas as pd
import pytest

from idx_signal import config, coverage, storage, warehouse


@pytest.fixture(autouse=True)
def data_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("IDX_DATA_DIR", str(tmp_path))
    return tmp_path


@pytest.fixture
def con(data_dir):
    connection = warehouse.connect(data_dir / "test.duckdb")
    yield connection
    connection.close()


def _universe(tickers, delisted=None):
    delisted = delisted or {}
    return pd.DataFrame(
        {
            "ticker": tickers,
            "name": tickers,
            "sector": "Finance",
            "board": "Main",
            "listing_date": pd.Timestamp("2000-01-01"),
            "delisted_on": [delisted.get(t) for t in tickers],
            "source": "test",
        }
    )


def _prices(ticker, dates):
    return pd.DataFrame(
        {
            "ticker": ticker,
            "date": pd.to_datetime(dates),
            "open": 1.0,
            "high": 1.0,
            "low": 1.0,
            "close": 1.0,
            "adj_close": 1.0,
            "volume": 100,
        }
    )


def test_views_created_only_for_present_sources(con):
    storage.write_raw(
        _universe(["BBCA"]), "universe", "load_date=2026-12-06", "universe"
    )
    (config.raw_dir() / "actions").mkdir(parents=True)  # empty source dir

    views = warehouse.create_raw_views(con)

    assert views == ["raw.universe"]
    # Re-running must be safe.
    assert warehouse.create_raw_views(con) == ["raw.universe"]


def test_view_reads_hive_partition_column(con):
    storage.write_raw(
        _prices("BBCA", ["2026-12-01"]), "prices", "load_date=2026-12-06", "BBCA"
    )
    warehouse.create_raw_views(con)

    columns = [c[0] for c in con.execute("DESCRIBE raw.prices").fetchall()]

    assert "load_date" in columns


def test_coverage_flags_ticker_without_prices(con):
    storage.write_raw(
        _universe(["BBCA", "XXXX"]), "universe", "load_date=2026-12-06", "universe"
    )
    storage.write_raw(
        _prices("BBCA", ["2026-12-01", "2026-12-02"]),
        "prices",
        "load_date=2026-12-06",
        "BBCA",
    )
    warehouse.create_raw_views(con)

    report = coverage.coverage_report(con).set_index("ticker")

    assert bool(report.loc["BBCA", "has_prices"]) is True
    assert report.loc["BBCA", "price_rows"] == 2
    assert pd.Timestamp(report.loc["BBCA", "last_price_date"]) == pd.Timestamp(
        "2026-12-02"
    )
    assert bool(report.loc["XXXX", "has_prices"]) is False
    assert report.loc["XXXX", "price_rows"] == 0


def test_coverage_uses_only_latest_universe_load(con):
    storage.write_raw(
        _universe(["OLDD", "BBCA"]), "universe", "load_date=2026-12-05", "universe"
    )
    storage.write_raw(
        _universe(["BBCA"]), "universe", "load_date=2026-12-06", "universe"
    )
    warehouse.create_raw_views(con)

    report = coverage.coverage_report(con)

    assert list(report["ticker"]) == ["BBCA"]


def test_summary_counts_delisted_coverage():
    report = pd.DataFrame(
        {
            "ticker": ["AAAA", "BBBB", "CCCC", "DDDD"],
            "delisted_on": [
                None,
                pd.Timestamp("2024-01-01"),
                pd.Timestamp("2023-01-01"),
                None,
            ],
            "has_prices": [True, True, False, False],
        }
    )

    assert coverage.summary(report) == {
        "tickers": 4,
        "with_prices": 2,
        "delisted": 2,
        "delisted_with_prices": 1,
    }


def test_price_rows_counts_each_date_once_across_load_dates(con):
    storage.write_raw(
        _universe(["BBCA"]), "universe", "load_date=2026-12-06", "universe"
    )
    for load in ["2026-12-05", "2026-12-06"]:
        storage.write_raw(
            _prices("BBCA", ["2026-12-01", "2026-12-02"]),
            "prices",
            f"load_date={load}",
            "BBCA",
        )
    warehouse.create_raw_views(con)

    report = coverage.coverage_report(con).set_index("ticker")

    assert report.loc["BBCA", "price_rows"] == 2
    assert pd.Timestamp(report.loc["BBCA", "first_price_date"]) == pd.Timestamp(
        "2026-12-01"
    )


def test_full_load_and_ihsg_helpers_empty_without_prices(con):
    warehouse.create_raw_views(con)
    assert warehouse.tickers_with_full_load(con) == set()
    assert warehouse.latest_ihsg_date(con) is None


def test_full_load_and_ihsg_helpers_read_prices(con):
    frame = pd.DataFrame(
        {
            "ticker": ["BBCA", "GOTO", "IHSG"],
            "date": pd.to_datetime(["2026-12-01", "2026-12-01", "2026-12-03"]),
            "close": 1.0,
            "load_kind": [None, "daily", "full"],
        }
    )
    storage.write_raw(frame, "prices", "load_date=2026-12-04", "prices")
    warehouse.create_raw_views(con)
    assert warehouse.tickers_with_full_load(con) == {"BBCA", "IHSG"}
    assert str(warehouse.latest_ihsg_date(con)) == "2026-12-03"
    # `before` leaves out loads made on that day or later.
    assert warehouse.latest_ihsg_date(con, before=date(2026, 12, 4)) is None
    latest = warehouse.latest_ihsg_date(con, before=date(2026, 12, 5))
    assert str(latest) == "2026-12-03"


def test_full_load_before_ignores_same_day_loads(con):
    def write(load, ticker, kind):
        frame = pd.DataFrame(
            {
                "ticker": [ticker],
                "date": pd.to_datetime(["2026-12-01"]),
                "load_kind": [kind],
            }
        )
        storage.write_raw(frame, "prices", f"load_date={load}", ticker)

    write("2026-12-03", "BBCA", "full")
    write("2026-12-04", "GOTO", "full")  # loaded earlier today
    warehouse.create_raw_views(con)
    assert warehouse.tickers_with_full_load(con) == {"BBCA", "GOTO"}
    assert warehouse.tickers_with_full_load(con, before=date(2026, 12, 4)) == {"BBCA"}


def test_recent_closes_takes_the_newest_load_of_each_day(con):
    assert warehouse.recent_closes(con, date(2026, 12, 1)).empty  # nothing loaded

    def write(load, day, close):
        frame = pd.DataFrame(
            {"ticker": ["AAAA"], "date": pd.to_datetime([day]), "close": [close]}
        )
        storage.write_raw(frame, "prices", f"load_date={load}", f"AAAA-{day}")

    write("2026-12-02", "2026-12-01", 125.0)
    write("2026-12-03", "2026-12-01", 100.0)
    write("2026-12-03", "2026-11-20", 90.0)  # before the start
    write("2026-12-04", "2026-12-01", 50.0)  # today's own load
    warehouse.create_raw_views(con)
    held = warehouse.recent_closes(con, date(2026, 12, 1), before=date(2026, 12, 4))
    assert held.to_dict("records") == [
        {"ticker": "AAAA", "date": date(2026, 12, 1), "close": 100.0}
    ]
