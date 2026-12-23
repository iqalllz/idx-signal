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
THURSDAY = date(2026, 12, 3)  # the trading day before TODAY
TUESDAY = date(2026, 12, 1)


@pytest.fixture(autouse=True)
def _tmp_data_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("IDX_DATA_DIR", str(tmp_path))


def yf_frame(symbols, days, splits=None, missing=(), zero_volume=()):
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
            vol = 0.0 if (sym, d) in zero_volume else 1000.0
            df.loc[row, (sym, "Volume")] = vol
            df.loc[row, (sym, "Dividends")] = 0.0
            df.loc[row, (sym, "Stock Splits")] = (
                dict(splits or {}).get(sym, {}).get(d, 0.0)
            )
    return df


class FakeDownload:
    """Stands in for yf.download: serves every weekday in [start, end)."""

    def __init__(self, splits=None, missing=(), zero_volume=(), empty_full=()):
        self.calls = []
        self.zero_volume = zero_volume
        self.empty_full = empty_full
        self.splits = splits
        self.missing = missing

    def __call__(self, symbols, start, end, **kwargs):
        self.calls.append((list(symbols), start, end))
        days, d = [], start
        while d < end:
            if d.weekday() < 5:
                days.append(d)
            d += timedelta(days=1)
        missing = dict(self.missing)
        if start == config.BACKFILL_START:
            for sym in self.empty_full:
                missing[sym] = days
        return yf_frame(symbols, days, self.splits, missing, self.zero_volume)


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
    # 3 symbols (AAAA, BBBB, IHSG) x 9 weekdays in [11-24, 12-04].
    assert result.rows_written == 27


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


def test_full_path_writes_actions_before_prices(monkeypatch):
    order = []
    real = storage.write_raw

    def spy(df, source, partition, name):
        order.append((source, name))
        return real(df, source, partition, name)

    monkeypatch.setattr(storage, "write_raw", spy)
    run(FakeDownload(splits={"BBBB.JK": {date(2026, 12, 2): 2.0}}))
    assert order.index(("actions", "BBBB")) < order.index(("prices", "BBBB"))


def test_needs_full_forces_full_reload():
    download = FakeDownload()
    result = run(download, needs_full={"BBBB", "ZZZZ"})  # ZZZZ not in tickers
    assert result.full_tickers == ["BBBB"]
    assert download.calls[1][0] == ["BBBB.JK"]
    assert set(read("prices", "BBBB")["load_kind"]) == {"full"}
    assert set(read("prices", "AAAA")["load_kind"]) == {"daily"}


def test_padded_holiday_row_returns_no_new_data():
    # Yahoo repeats the previous close with zero volume instead of omitting.
    download = FakeDownload(zero_volume={("^JKSE", TODAY)})
    result = run(download, expected_active={"AAAA", "BBBB"}, since=THURSDAY)
    assert result.no_new_data
    assert not (config.raw_dir() / "prices").exists()


def test_rerun_flipping_full_to_daily_removes_stale_actions():
    split = FakeDownload(splits={"BBBB.JK": {date(2026, 12, 2): 2.0}})
    run(split)
    assert storage.raw_exists("actions", f"load_date={LOAD_DATE}", "BBBB")
    run(FakeDownload())
    assert not storage.raw_exists("actions", f"load_date={LOAD_DATE}", "BBBB")
    assert set(read("prices", "BBBB")["load_kind"]) == {"daily"}


def test_empty_full_reload_falls_back_to_daily():
    download = FakeDownload(
        splits={"BBBB.JK": {date(2026, 12, 2): 2.0}}, empty_full=["BBBB.JK"]
    )
    result = run(download)
    assert result.full_tickers == []
    assert "BBBB" in result.empty_tickers
    assert "BBBB" in result.daily_tickers
    assert set(read("prices", "BBBB")["load_kind"]) == {"daily"}


def test_blocking_ignores_expected_tickers_we_did_not_fetch():
    # 30 of 40 expected are missing today, but only 10 were requested, all fine.
    expected = {f"T{i:03d}" for i in range(40)}
    run(FakeDownload(), tickers=sorted(expected)[30:], expected_active=expected)


def test_holiday_returns_no_new_data_without_block_check():
    download = FakeDownload(
        missing={s: [TODAY] for s in ("AAAA.JK", "BBBB.JK", "^JKSE")}
    )
    result = run(download, expected_active={"AAAA", "BBBB"}, since=THURSDAY)
    assert result.no_new_data
    assert result.rows_written == 0
    assert not (config.raw_dir() / "prices").exists()


def _no_rows_today(tickers=("AAAA", "BBBB")):
    """Yahoo before the market opens (or on a holiday): nobody has a row today."""
    return {s: [TODAY] for s in [*(f"{t}.JK" for t in tickers), "^JKSE"]}


def test_missed_days_are_loaded_when_the_last_day_has_no_row():
    # Wednesday and Thursday were never loaded; Friday has no IHSG row.
    result = run(FakeDownload(missing=_no_rows_today()), since=TUESDAY)
    assert not result.no_new_data
    assert result.latest_day == THURSDAY
    for t in ("AAAA", "IHSG"):
        assert read("prices", t)["date"].max() == THURSDAY


def test_missed_days_are_loaded_without_the_padded_holiday():
    # Yahoo pads the holiday for every symbol. Loading that row would turn the
    # holiday into a trading day (dim_date is built from IHSG's rows).
    padded = {(s, TODAY) for s in ("AAAA.JK", "BBBB.JK", "^JKSE")}
    result = run(FakeDownload(zero_volume=padded), since=TUESDAY)
    assert result.latest_day == THURSDAY
    for t in ("AAAA", "IHSG"):
        assert read("prices", t)["date"].max() == THURSDAY


def test_blocked_check_uses_the_newest_day_loaded():
    tickers = [f"T{i:03d}" for i in range(40)]
    missing = _no_rows_today(tickers)
    for t in tickers[:30]:
        missing[f"{t}.JK"] = [THURSDAY, TODAY]
    with pytest.raises(prices.FetchLooksBlocked, match="30 of 40.*2026-12-03"):
        run(
            FakeDownload(missing=missing),
            tickers=tickers,
            expected_active=set(tickers),
            since=TUESDAY,
        )
    assert not (config.raw_dir() / "prices").exists()


def test_missed_day_with_an_action_still_triggers_a_full_reload():
    download = FakeDownload(
        splits={"BBBB.JK": {THURSDAY: 2.0}}, missing=_no_rows_today()
    )
    result = run(download, since=TUESDAY)
    assert result.full_tickers == ["BBBB"]
    assert set(read("prices", "BBBB")["load_kind"]) == {"full"}
    assert read("actions", "BBBB")["date"].tolist() == [THURSDAY]


def test_full_reload_ends_on_the_newest_real_day():
    # The history download must not bring the padded holiday back in.
    padded = {(s, TODAY) for s in ("AAAA.JK", "BBBB.JK", "^JKSE")}
    run(FakeDownload(zero_volume=padded), since=TUESDAY, needs_full={"BBBB"})
    assert read("prices", "BBBB")["date"].max() == THURSDAY


class NoIndexClose(FakeDownload):
    """Yahoo on the morning after: the index has a row for TODAY but no close."""

    def __call__(self, symbols, start, end, **kwargs):
        df = super().__call__(symbols, start, end, **kwargs)
        if "^JKSE" in symbols:
            row = pd.Timestamp(TODAY, tz="Asia/Jakarta")
            df.loc[row, ("^JKSE", ["Close", "Adj Close"])] = np.nan
            df.loc[row, ("^JKSE", "Volume")] = 0.0
        return df


def test_index_without_a_close_counts_when_stocks_traded():
    result = run(NoIndexClose(), since=THURSDAY)
    assert result.latest_day == TODAY
    assert read("prices", "AAAA")["date"].max() == TODAY
    assert read("prices", "IHSG")["close"].isna().tolist()[-1]  # as Yahoo sent it


def test_index_without_a_close_is_a_holiday_when_no_stock_traded():
    padded = {(s, TODAY) for s in ("AAAA.JK", "BBBB.JK")}
    result = run(NoIndexClose(zero_volume=padded), since=THURSDAY)
    assert result.no_new_data


class NoStockClose(FakeDownload):
    """Yahoo in the small hours: TODAY's stock rows have open, high, low and
    volume but no close yet (seen for 831-834 stocks on 16, 17 and 21 Dec)."""

    def __init__(self, without_close=("AAAA.JK", "BBBB.JK"), **kwargs):
        super().__init__(**kwargs)
        self.without_close = without_close

    def __call__(self, symbols, start, end, **kwargs):
        df = super().__call__(symbols, start, end, **kwargs)
        row = pd.Timestamp(TODAY, tz="Asia/Jakarta")
        for sym in self.without_close:
            if sym in symbols and row in df.index:
                df.loc[row, (sym, ["Close", "Adj Close"])] = np.nan
        return df


def test_newest_day_without_stock_closes_is_not_loaded_yet():
    result = run(NoStockClose(), since=THURSDAY)
    assert result.no_new_data
    assert result.waiting_day == TODAY and result.waiting_stocks == 2
    assert not (config.raw_dir() / "prices").exists()


def test_one_stock_without_a_close_holds_the_day_back():
    result = run(NoStockClose(without_close=("BBBB.JK",)), since=THURSDAY)
    assert result.no_new_data
    assert result.waiting_day == TODAY and result.waiting_stocks == 1


def test_complete_missed_days_load_while_the_newest_waits():
    result = run(NoStockClose(), since=TUESDAY)
    assert not result.no_new_data
    assert result.latest_day == THURSDAY
    assert result.waiting_day == TODAY and result.waiting_stocks == 2
    for t in ("AAAA", "IHSG"):
        assert read("prices", t)["date"].max() == THURSDAY


def test_a_complete_day_has_nothing_waiting():
    result = run(FakeDownload(), since=THURSDAY)
    assert result.latest_day == TODAY
    assert result.waiting_day is None and result.waiting_stocks == 0


def test_empty_warehouse_loads_even_on_a_holiday():
    # since=None: nothing is loaded yet, so every day in the window is new.
    result = run(FakeDownload(missing=_no_rows_today()))
    assert result.latest_day == THURSDAY


def _window_days():
    """Every weekday in the fetch window, as the fake serves them."""
    start = TODAY - timedelta(days=prices.DAILY_WINDOW_DAYS)
    return [
        start + timedelta(days=i)
        for i in range((TODAY - start).days + 1)
        if (start + timedelta(days=i)).weekday() < 5
    ]


def test_all_empty_window_raises_blocked_not_holiday():
    # Yahoo throttled us: every symbol, IHSG included, has no row all window.
    gone = {s: _window_days() for s in ("AAAA.JK", "BBBB.JK", "^JKSE")}
    with pytest.raises(prices.FetchLooksBlocked, match="no rows"):
        run(FakeDownload(missing=gone))
    assert not (config.raw_dir() / "prices").exists()


def test_ihsg_missing_whole_window_raises_even_if_stocks_return():
    gone = {"^JKSE": _window_days()}
    with pytest.raises(prices.FetchLooksBlocked, match="IHSG"):
        run(FakeDownload(missing=gone))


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


def test_remove_raw_is_idempotent():
    storage.write_raw(pd.DataFrame({"a": [1]}), "actions", "load_date=x", "T")
    storage.remove_raw("actions", "load_date=x", "T")
    storage.remove_raw("actions", "load_date=x", "T")
    assert not storage.raw_exists("actions", "load_date=x", "T")


def loaded(ticker, close, day=THURSDAY):
    """What the warehouse already holds: one close (Yahoo serves 100 for all)."""
    return pd.DataFrame({"ticker": [ticker], "date": [day], "close": [close]})


def test_a_close_yahoo_changed_triggers_a_full_reload():
    # After a rights issue Yahoo scales earlier prices without recording an action:
    # Thursday was 125 when we loaded it and is 100 now.
    result = run(
        FakeDownload(),
        loaded_closes=pd.concat([loaded("AAAA", 100.0), loaded("BBBB", 125.0)]),
    )
    assert result.full_tickers == ["BBBB"]
    assert set(read("prices", "BBBB")["load_kind"]) == {"full"}
    assert set(read("prices", "AAAA")["load_kind"]) == {"daily"}


def test_rounding_and_missing_closes_do_not_trigger_a_reload():
    held = pd.concat([loaded("AAAA", 100.2), loaded("BBBB", np.nan)])
    assert run(FakeDownload(), loaded_closes=held).full_tickers == []


def test_a_changed_index_close_does_not_trigger_a_reload():
    held = loaded("IHSG", 125.0)
    assert run(FakeDownload(), loaded_closes=held).full_tickers == []
