"""Tests for reading the saved trades and storing the simulation."""

import ast
from datetime import date
from pathlib import Path

import duckdb
import pandas as pd
import pytest
from test_backtest_store import make_result, write

import idx_signal.portfolio
from idx_signal.portfolio import store
from idx_signal.portfolio.run import DAILY, RESULTS


@pytest.fixture
def con():
    connection = duckdb.connect(":memory:")
    yield connection
    connection.close()


def make_results(portfolio="ma_cross", **changes) -> pd.DataFrame:
    row = dict.fromkeys(RESULTS, 0.5) | {
        "portfolio": portfolio,
        "period": "since_2023",
        "start_date": date(2023, 1, 1),
        "end_date": date(2026, 1, 15),
        "max_positions": 10,
        "max_new_per_day": 2,
        "is_main": True,
        "start_balance": 100_000_000,
        "random_runs": 1000,
        "trades_taken": 3,
        "verdict": "helps",
    }
    return pd.DataFrame([row | changes], columns=RESULTS)


def make_daily(portfolio="ma_cross") -> pd.DataFrame:
    row = dict.fromkeys(DAILY, 1e8) | {
        "portfolio": portfolio,
        "period": "since_2023",
        "date": date(2023, 1, 2),
    }
    return pd.DataFrame([row], columns=DAILY)


def rows(con, table):
    return con.execute(f"SELECT run_id, portfolio FROM backtest.{table}").fetchall()


def test_load_trades_gives_the_latest_run(con):
    run_id = write(con, make_result("AAAA"))
    loaded_id, data_end, trades = store.load_trades(con)
    assert loaded_id == run_id
    assert data_end == date(2026, 1, 15)
    assert list(trades["ticker"]) == ["AAAA"]
    # Plain dates, as in the price frames: datetime64 would never match them.
    assert trades["entry_signal_date"][0] == date(2026, 1, 5)
    assert type(trades["exit_date"][0]) is date


def test_write_and_replace(con):
    first = write(con, make_result())
    store.write_portfolios(con, make_results("donchian"), make_daily("donchian"), first)
    second = write(con, make_result())
    store.write_portfolios(con, make_results(), make_daily(), second)
    for table in ("portfolio_results", "portfolio_daily"):
        assert rows(con, table) == [(second, "ma_cross")]


def test_missing_numbers_become_null(con):
    run_id = write(con, make_result())
    results = make_results(win_rate=float("nan"))
    store.write_portfolios(con, results, make_daily(), run_id)
    query = "SELECT win_rate FROM backtest.portfolio_results"
    assert con.execute(query).fetchall() == [(None,)]


def test_refuses_when_the_backtest_changed(con):
    old = write(con, make_result())
    store.write_portfolios(con, make_results(), make_daily(), old)
    write(con, make_result())  # a new backtest while the simulation runs
    with pytest.raises(store.RunChanged):
        store.write_portfolios(con, make_results("donchian"), make_daily(), old)
    assert rows(con, "portfolio_results") == [(old, "ma_cross")]


def test_failure_keeps_the_old_tables(con):
    run_id = write(con, make_result())
    store.write_portfolios(con, make_results(), make_daily(), run_id)
    broken = make_daily("donchian").drop(columns="ihsg")
    with pytest.raises(duckdb.Error):
        store.write_portfolios(con, make_results("donchian"), broken, run_id)
    for table in ("portfolio_results", "portfolio_daily"):
        assert rows(con, table) == [(run_id, "ma_cross")]


def test_only_its_two_tables_change(con):
    run_id = write(con, make_result())
    con.execute("CREATE SCHEMA signals")
    con.execute("CREATE TABLE signals.live_pairs AS SELECT 'AAAA' AS ticker")

    def everything():
        names = con.execute(
            "SELECT table_schema, table_name FROM information_schema.tables"
            " WHERE table_name NOT LIKE 'portfolio%' ORDER BY ALL"
        ).fetchall()
        return {n: con.execute(f"FROM {n[0]}.{n[1]}").fetchall() for n in names}

    before = everything()
    assert len(before) == 7
    store.write_portfolios(con, make_results(), make_daily(), run_id)
    assert repr(everything()) == repr(before)  # repr: NaN is not equal to itself


def test_portfolio_cannot_send():
    # The simulation looks back; nothing in it may reach the digest or Telegram.
    folder = Path(idx_signal.portfolio.__file__).parent
    files = sorted(folder.glob("*.py"))
    assert len(files) == 5
    for file in files:
        for node in ast.walk(ast.parse(file.read_text())):
            names = []
            if isinstance(node, ast.ImportFrom):
                names = [node.module or ""]
            elif isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            assert not [n for n in names if "signals" in n or "telegram" in n], file
