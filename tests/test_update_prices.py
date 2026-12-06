"""Tests for the incremental daily fetch. No network: download is faked."""

from datetime import date, timedelta

import numpy as np
import pandas as pd
import pytest

from idx_signal import config, prices, storage

FIELDS = [
    "Open",
    "High",
    "Low",
    "Close",
    "Adj Close",
    "Volume",
    "Dividends",
    "Stock Splits",
]
TODAY = date(2026, 12, 4)  # a Friday
LOAD_DATE = date(2026, 12, 4)


@pytest.fixture(autouse=True)
def _tmp_data_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("IDX_DATA_DIR", str(tmp_path))


def yf_frame(symbols, days, splits=None, missing=()):
    """yfinance-shaped frame: one row per day for each symbol.

    `missing` maps symbol -> days with no row (NaN, as Yahoo returns them);
    `splits` maps symbol -> {day: ratio}.
    """
    index = pd.DatetimeIndex([pd.Timestamp(d) for d in days], tz="Asia/Jakarta")
    columns = pd.MultiIndex.from_product([list(symbols), FIELDS])
    df = pd.DataFrame(np.nan, index=index, columns=columns)
    for sym in symbols:
        for i, d in enumerate(days):
            if d in dict(missing).get(sym, ()):
                continue
            row = index[i]
            for field in ["Open", "High", "Low", "Close", "Adj Close"]:
                df.loc[row, (sym, field)] = 100.0
            df.loc[row, (sym, "Volume")] = 1000.0
            df.loc[row, (sym, "Dividends")] = 0.0
            df.loc[row, (sym, "Stock Splits")] = (
                dict(splits or {}).get(sym, {}).get(d, 0.0)
            )
    return df


class FakeDownload:
    """Stands in for yf.download: serves every weekday in [start, end)."""

    def __init__(self, splits=None, missing=()):
        self.calls = []
        self.splits = splits
        self.missing = missing

    def __call__(self, symbols, start, end, **kwargs):
        self.calls.append((list(symbols), start, end))
        days, d = [], start
        while d < end:
            if d.weekday() < 5:
                days.append(d)
            d += timedelta(days=1)
        return yf_frame(symbols, days, self.splits, self.missing)


def read(source, ticker):
    path = config.raw_dir() / source / f"load_date={LOAD_DATE}" / f"{ticker}.parquet"
    return pd.read_parquet(path)


def run(download, tickers=("AAAA", "BBBB"), **kwargs):
    return prices.update_prices(
        list(tickers),
        TODAY,
        LOAD_DATE,
        download=download,
        sleep=lambda s: None,
        **kwargs,
    )


def test_window_rows_written_as_daily():
    result = run(FakeDownload())
    assert result.daily_tickers == ["AAAA", "BBBB", "IHSG"]
    assert result.full_tickers == []
    for t in ("AAAA", "BBBB"):
        df = read("prices", t)
        assert set(df["load_kind"]) == {"daily"}
        assert df["date"].min() >= TODAY - timedelta(days=prices.DAILY_WINDOW_DAYS)
        assert not storage.raw_exists("actions", f"load_date={LOAD_DATE}", t)
    assert result.rows_written > 0


def test_action_in_window_triggers_full_reload():
    split_day = date(2026, 12, 2)
    download = FakeDownload(splits={"BBBB.JK": {split_day: 2.0}})
    result = run(download)
    assert result.full_tickers == ["BBBB"]
    symbols, start, end = download.calls[1]
    assert symbols == ["BBBB.JK"]
    assert (start, end) == (config.BACKFILL_START, TODAY + timedelta(days=1))
    df = read("prices", "BBBB")
    assert set(df["load_kind"]) == {"full"}
    assert df["date"].min() < TODAY - timedelta(days=prices.DAILY_WINDOW_DAYS)
    # The full file carries the ticker's actions, or staging would lose them.
    actions = read("actions", "BBBB")
    assert set(actions["load_kind"]) == {"full"}
    assert set(read("prices", "AAAA")["load_kind"]) == {"daily"}


def test_holiday_returns_no_new_data_without_block_check():
    download = FakeDownload(
        missing={s: [TODAY] for s in ("AAAA.JK", "BBBB.JK", "^JKSE")}
    )
    result = run(download, expected_active={"AAAA", "BBBB"})
    assert result.no_new_data
    assert result.rows_written == 0
    assert not (config.raw_dir() / "prices").exists()


def test_blocked_fetch_raises():
    tickers = [f"T{i:03d}" for i in range(40)]
    gone = {f"{t}.JK": [TODAY] for t in tickers[:30]}
    with pytest.raises(prices.FetchLooksBlocked, match="30"):
        run(FakeDownload(missing=gone), tickers=tickers, expected_active=set(tickers))
    assert not (config.raw_dir() / "prices").exists()


def test_same_load_date_rerun_overwrites_files():
    run(FakeDownload())
    run(FakeDownload())
    folder = config.raw_dir() / "prices" / f"load_date={LOAD_DATE}"
    assert sorted(p.name for p in folder.iterdir()) == [
        "AAAA.parquet",
        "BBBB.parquet",
        "IHSG.parquet",
    ]


def test_since_widens_window():
    download = FakeDownload()
    since = TODAY - timedelta(days=30)
    run(download, since=since)
    assert download.calls[0][1] == since + timedelta(days=1)
