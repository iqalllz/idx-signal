"""Tests for price backfill. No network: yfinance download is faked."""

from datetime import date

import numpy as np
import pandas as pd
import pytest

from idx_signal import prices, storage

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


def make_yf_frame(
    symbols=("BBCA.JK", "TLKM.JK"), nan_symbols=(), dividends=None, splits=None
):
    """Hand-built frame shaped like yf.download(group_by="ticker", actions=True).

    Index is tz-aware midnight Asia/Jakarta; columns are (symbol, field).
    """
    index = pd.DatetimeIndex(["2026-12-03", "2026-12-04"], tz="Asia/Jakarta")
    columns = pd.MultiIndex.from_product([list(symbols), FIELDS])
    df = pd.DataFrame(np.nan, index=index, columns=columns)
    for sym in symbols:
        if sym in nan_symbols:
            continue
        for field in ["Open", "High", "Low", "Close", "Adj Close"]:
            df[(sym, field)] = [100.0, 101.0]
        df[(sym, "Volume")] = [1000.0, 2000.0]
        df[(sym, "Dividends")] = 0.0
        df[(sym, "Stock Splits")] = 0.0
    for sym, value in (dividends or {}).items():
        df.loc[index[1], (sym, "Dividends")] = value
    for sym, value in (splits or {}).items():
        df.loc[index[0], (sym, "Stock Splits")] = value
    return df


MAPPING = {"BBCA.JK": "BBCA", "TLKM.JK": "TLKM"}


def test_to_yf_symbol():
    assert prices.to_yf_symbol("BBCA") == "BBCA.JK"


def test_reshape_long_format_and_columns():
    p, a, empty = prices.reshape_download(make_yf_frame(), MAPPING)
    assert list(p.columns) == prices.PRICE_COLUMNS
    assert list(a.columns) == prices.ACTION_COLUMNS
    assert len(p) == 4
    assert set(p["ticker"]) == {"BBCA", "TLKM"}
    assert empty == []


def test_reshape_drops_all_nan_symbol_and_reports_it():
    raw = make_yf_frame(nan_symbols=["TLKM.JK"])
    p, _, empty = prices.reshape_download(raw, MAPPING)
    assert set(p["ticker"]) == {"BBCA"}
    assert empty == ["TLKM"]


def test_reshape_keeps_jakarta_date():
    p, _, _ = prices.reshape_download(make_yf_frame(), MAPPING)
    assert date(2026, 12, 4) in set(p["date"])
    # UTC conversion would have shifted midnight Jakarta to the previous day.
    assert date(2026, 12, 2) not in set(p["date"])


def test_reshape_actions_only_nonzero():
    raw = make_yf_frame(dividends={"BBCA.JK": 50.0}, splits={"TLKM.JK": 5.0})
    _, a, _ = prices.reshape_download(raw, MAPPING)
    assert len(a) == 2
    bbca = a[a["ticker"] == "BBCA"].iloc[0]
    assert bbca["dividend"] == 50.0 and bbca["date"] == date(2026, 12, 4)
    tlkm = a[a["ticker"] == "TLKM"].iloc[0]
    assert tlkm["split_ratio"] == 5.0 and tlkm["date"] == date(2026, 12, 3)


def test_reshape_single_symbol_flat_columns():
    """Defensive: a flat (field-only) frame is treated as the lone symbol."""
    flat = make_yf_frame(symbols=("BBCA.JK",))["BBCA.JK"]
    p, _, empty = prices.reshape_download(flat, {"BBCA.JK": "BBCA"})
    assert set(p["ticker"]) == {"BBCA"}
    assert empty == []


class FakeDownload:
    """Records calls; returns a frame covering the requested symbols."""

    def __init__(self, fail_times=0):
        self.calls = []
        self.fail_times = fail_times

    def __call__(self, symbols, **kwargs):
        self.calls.append((list(symbols), kwargs))
        if self.fail_times > 0:
            self.fail_times -= 1
            raise RuntimeError("boom")
        return make_yf_frame(symbols=symbols)


@pytest.fixture(autouse=True)
def data_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("IDX_DATA_DIR", str(tmp_path))


LOAD = date(2026, 12, 6)


def run(tickers, download, sleeps):
    return prices.backfill_prices(
        tickers,
        date(2026, 12, 3),
        date(2026, 12, 4),
        LOAD,
        download=download,
        sleep=sleeps.append,
    )


def test_backfill_skips_already_written_tickers():
    storage.write_raw(pd.DataFrame({"x": [1]}), "prices", f"load_date={LOAD}", "BBCA")
    fake = FakeDownload()
    run(["BBCA", "TLKM"], fake, [])
    requested = [s for call in fake.calls for s in call[0]]
    assert "BBCA.JK" not in requested
    assert "TLKM.JK" in requested


def test_backfill_retries_failed_batch():
    fake = FakeDownload(fail_times=1)
    sleeps = []
    run(["BBCA"], fake, sleeps)
    assert 2 in sleeps
    assert len(fake.calls) == 2


def test_backfill_reraises_after_max_retries():
    fake = FakeDownload(fail_times=99)
    sleeps = []
    with pytest.raises(RuntimeError):
        run(["BBCA"], fake, sleeps)
    assert sleeps == [2, 4, 8]


def test_backfill_always_includes_ihsg():
    fake = FakeDownload()
    run(["BBCA"], fake, [])
    requested = [s for call in fake.calls for s in call[0]]
    assert "^JKSE" in requested
    assert storage.raw_exists("prices", f"load_date={LOAD}", "IHSG")
    assert fake.calls[0][1]["end"] == date(2026, 12, 5)


def test_backfill_writes_actions_only_when_present():
    class Div(FakeDownload):
        def __call__(self, symbols, **kwargs):
            return make_yf_frame(symbols=symbols, dividends={"BBCA.JK": 10.0})

    run(["BBCA", "TLKM"], Div(), [])
    assert storage.raw_exists("actions", f"load_date={LOAD}", "BBCA")
    assert not storage.raw_exists("actions", f"load_date={LOAD}", "TLKM")


def test_backfill_resume_after_crash_between_actions_and_prices(monkeypatch):
    """A crash on the prices write must not strand the ticker's actions."""

    class Div(FakeDownload):
        def __call__(self, symbols, **kwargs):
            return make_yf_frame(symbols=symbols, dividends={"BBCA.JK": 10.0})

    real_write = storage.write_raw

    def failing_write(df, source, partition, name):
        if source == "prices" and name == "BBCA":
            raise OSError("disk full")
        return real_write(df, source, partition, name)

    monkeypatch.setattr(storage, "write_raw", failing_write)
    with pytest.raises(OSError):
        run(["BBCA"], Div(), [])

    monkeypatch.setattr(storage, "write_raw", real_write)
    run(["BBCA"], Div(), [])
    assert storage.raw_exists("prices", f"load_date={LOAD}", "BBCA")
    assert storage.raw_exists("actions", f"load_date={LOAD}", "BBCA")


def test_backfill_resume_after_crash_on_actions_write(monkeypatch):
    """Prices file is the 'done' marker, so it must never exist without actions."""

    class Div(FakeDownload):
        def __call__(self, symbols, **kwargs):
            return make_yf_frame(symbols=symbols, dividends={"BBCA.JK": 10.0})

    real_write = storage.write_raw

    def failing_write(df, source, partition, name):
        if source == "actions":
            raise OSError("disk full")
        return real_write(df, source, partition, name)

    monkeypatch.setattr(storage, "write_raw", failing_write)
    with pytest.raises(OSError):
        run(["BBCA"], Div(), [])

    monkeypatch.setattr(storage, "write_raw", real_write)
    run(["BBCA"], Div(), [])
    assert storage.raw_exists("actions", f"load_date={LOAD}", "BBCA")


def test_write_batch_marks_full():
    raw = make_yf_frame(symbols=["BBCA.JK"], dividends={"BBCA.JK": 10.0})
    prices._write_batch(raw, {"BBCA.JK": "BBCA"}, f"load_date={LOAD}")
    for source in ("prices", "actions"):
        path = storage._raw_path(source, f"load_date={LOAD}", "BBCA")
        assert set(pd.read_parquet(path)["load_kind"]) == {"full"}
