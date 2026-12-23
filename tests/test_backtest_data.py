from datetime import date, timedelta

import duckdb
import numpy as np
import pandas as pd
import pytest

from idx_signal.backtest.data import (
    load_companies,
    load_ihsg,
    load_prices,
    market_weak,
)


@pytest.fixture
def con(tmp_path):
    con = duckdb.connect(str(tmp_path / "t.duckdb"))
    con.execute("CREATE SCHEMA marts")
    con.execute(
        """CREATE TABLE marts.fct_daily_price (
            ticker VARCHAR, date DATE, trading_day_index INTEGER, is_index BOOLEAN,
            open_traded DOUBLE, close_traded DOUBLE,
            adj_open DOUBLE, adj_high DOUBLE, adj_low DOUBLE, adj_close DOUBLE,
            volume BIGINT, value_traded DOUBLE, has_trade BOOLEAN,
            split_factor_after DOUBLE)"""
    )
    con.execute(
        """CREATE TABLE marts.dim_company (
            ticker VARCHAR, board VARCHAR, is_delisted BOOLEAN, has_prices BOOLEAN)"""
    )
    # AAAA: 25 days, value_traded = 100 * (i + 1). Inserted in reverse date order
    # to prove load_prices sorts. IHSG shares the same dates.
    d0 = date(2024, 1, 1)
    for i in reversed(range(25)):
        d = d0 + timedelta(days=i)
        for tk, idx in (("AAAA", False), ("IHSG", True)):
            con.execute(
                "INSERT INTO marts.fct_daily_price VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,1.0)",
                [tk, d, i, idx, 10, 10, 10, 11, 9, 10, 1000, 100.0 * (i + 1), True],
            )
    return con


def test_load_prices_excludes_index_and_sorts(con):
    prices = load_prices(con)
    assert list(prices) == ["AAAA"]
    df = prices["AAAA"]
    assert df["date"].is_monotonic_increasing
    # datetime.date, not numpy datetime64: the engine and rules compare with date.
    assert type(df["date"].iloc[0]) is date
    assert list(df.index) == list(range(25))
    assert list(df.columns) == [
        "date", "trading_day_index", "open_traded", "close_traded", "adj_open",
        "adj_high", "adj_low", "adj_close", "volume", "value_traded", "has_trade",
        "split_factor_after", "adv20", "market_weak",
    ]  # fmt: skip


def test_adv20_uses_only_past_and_today(con):
    df = load_prices(con)["AAAA"]
    assert df["adv20"].iloc[:19].isna().all()  # rows 0..18: fewer than 20 rows
    # row 19 = mean of rows 0..19 = 100 * mean(1..20) = 1050
    assert df["adv20"].iloc[19] == pytest.approx(1050.0)
    # row 24 = mean of rows 5..24 = 100 * mean(6..25) = 1550; row 25+ never leaks in
    assert df["adv20"].iloc[24] == pytest.approx(1550.0)


def test_load_ihsg(con):
    df = load_ihsg(con)
    assert list(df.columns) == ["date", "adj_close"]
    assert len(df) == 25 and df["date"].is_monotonic_increasing
    assert type(df["date"].iloc[0]) is date


def test_board_history_unknown_flag(con):
    con.execute(
        """INSERT INTO marts.dim_company VALUES
        ('AAAA','Akselerasi',false,true), ('BBBB','Pemantauan Khusus',false,true),
        ('CCCC','Utama',false,true), ('DDDD',NULL,true,false)"""
    )
    flags = load_companies(con).set_index("ticker")["board_history_unknown"]
    assert flags.to_dict() == {
        "AAAA": True, "BBBB": True, "CCCC": False, "DDDD": False,
    }  # fmt: skip


def ihsg(closes):
    """An index frame with one row per day, as load_ihsg returns it."""
    start = date(2024, 1, 1)
    return pd.DataFrame(
        {
            "date": [start + timedelta(days=i) for i in range(len(closes))],
            "adj_close": np.asarray(closes, dtype=float),
        }
    )


def test_market_weak_is_false_until_200_closes_exist():
    weak = market_weak(ihsg(np.linspace(8000, 6000, 201)))
    assert weak.dtype == bool
    assert not weak.iloc[:199].any()
    assert weak.iloc[199:].all()


def test_market_at_its_average_is_not_weak():
    assert not market_weak(ihsg([7000.0] * 250)).any()


def test_market_weak_takes_the_last_known_close_when_the_newest_is_missing():
    weak = market_weak(ihsg([*np.linspace(8000, 6000, 200), np.nan]))
    assert weak.iloc[-1]


def test_market_weak_never_looks_ahead():
    closes = 7000 + np.cumsum(np.random.default_rng(0).normal(0, 60, 300))
    full = market_weak(ihsg(closes))
    assert full.any() and not full.iloc[199:].all()
    for k in range(195, 300):
        assert market_weak(ihsg(closes[: k + 1])).equals(full.iloc[: k + 1])


def test_load_prices_adds_market_weak_by_date(con):
    # 230 more days of a falling index; BBBB trades on two of them only.
    start = date(2024, 2, 1)
    days = [start + timedelta(days=i) for i in range(230)]
    for i, day in enumerate(days):
        con.execute(
            "INSERT INTO marts.fct_daily_price VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,1.0)",
            ["IHSG", day, 25 + i, True, *[9000 - 10 * i] * 6, 1, 1.0, True],
        )
    for day in (days[0], days[-1]):
        con.execute(
            "INSERT INTO marts.fct_daily_price VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,1.0)",
            ["BBBB", day, 0, False, *[10] * 6, 1, 1.0, True],
        )
    prices = load_prices(con)
    assert all(f["market_weak"].dtype == bool for f in prices.values())
    assert prices["BBBB"]["market_weak"].tolist() == [False, True]
