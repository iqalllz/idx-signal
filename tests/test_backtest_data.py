from datetime import date, timedelta

import duckdb
import pytest

from idx_signal.backtest.data import load_companies, load_ihsg, load_prices


@pytest.fixture
def con(tmp_path):
    con = duckdb.connect(str(tmp_path / "t.duckdb"))
    con.execute("CREATE SCHEMA marts")
    con.execute(
        """CREATE TABLE marts.fct_daily_price (
            ticker VARCHAR, date DATE, trading_day_index INTEGER, is_index BOOLEAN,
            open_traded DOUBLE, close_traded DOUBLE,
            adj_open DOUBLE, adj_high DOUBLE, adj_low DOUBLE, adj_close DOUBLE,
            volume BIGINT, value_traded DOUBLE, has_trade BOOLEAN)"""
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
                "INSERT INTO marts.fct_daily_price VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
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
        "adv20",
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
