"""Tests for writing backtest results to the warehouse (no dbt needed)."""

from datetime import date

import duckdb
import pandas as pd
import pytest

from idx_signal.backtest import store
from idx_signal.backtest.gate import GATE_COLUMNS
from idx_signal.backtest.walkforward import (
    FOLD_PARAMS_COLUMNS,
    SKIPS_COLUMNS,
    TRADES_COLUMNS,
    BacktestResult,
)

COVERAGE = {
    "stocks_tested": 3,
    "delisted_included": 1,
    "delisted_without_prices": 2,
    "board_history_unknown": 1,
}


def make_result(ticker: str = "AAAA", net: float = 0.05) -> BacktestResult:
    """One strategy, one trade, one fold: the smallest realistic result."""
    trade = {
        "strategy": "ma_cross",
        "fold": "2026",
        "params_key": "fast=5,slow=20",
        "ticker": ticker,
        "entry_signal_date": date(2026, 1, 5),
        "entry_date": date(2026, 1, 6),
        "entry_price": 100.0,
        "shares": 1000,
        "exit_signal_date": None,  # a forced exit has no decision day
        "exit_date": date(2026, 1, 8),
        "exit_price": 105.0,
        "exit_reason": "forced_exit",
        "holding_days": 2,
        "gross_return": net + 0.004,
        "net_return": net,
        "entry_idx": 1,
        "exit_idx": 3,
    }
    fold_params = {
        "strategy": "ma_cross",
        "fold": "2026",
        "params_key": None,  # no eligible set: the column is nullable
        "sets_tried": 4,
        "sets_eligible": 0,
        "tune_trades": 0,
        "tune_mean_net": float("nan"),
    }
    skips = {
        "strategy": "ma_cross",
        "ticker": ticker,
        "fold": "2026",
        "ara_no_fill": 1,
        "liquidity": 2,
        "zero_lots": 3,
        "no_trade_day": 4,
        "overlap": 5,
    }
    return BacktestResult(
        trades=pd.DataFrame([trade], columns=TRADES_COLUMNS),
        fold_params=pd.DataFrame([fold_params], columns=FOLD_PARAMS_COLUMNS),
        skips=pd.DataFrame([skips], columns=SKIPS_COLUMNS),
        coverage=dict(COVERAGE),
    )


def make_baseline() -> pd.DataFrame:
    return pd.DataFrame(
        {
            "strategy": ["ma_cross"] * 2,
            "repeat": [0, 1],
            "pairs_qualified": [3, 5],
            "mean_net": [0.01, 0.02],
            "day_mean_net": [0.0, float("nan")],
        }
    )


def make_gate(**changes) -> pd.DataFrame:
    """The gate row that belongs to make_result(): one trade, so it fails."""
    row = {
        "strategy": "ma_cross",
        "on_trial": False,
        "trades": 1,
        "signal_days": 1,
        "win_rate": 1.0,
        "mean_net": 0.05,
        "day_mean_net": 0.05,
        "years_judged": 0,
        "years_positive": 0,
        "random_high_mean_net": float("nan"),
        "random_high_day_mean_net": 0.02,
        "busiest_days_share": 1.0,
        "passes": False,
        "fail_reason": "only 0 test years have 30 trades, needs 3",
    }
    return pd.DataFrame([row | changes], columns=GATE_COLUMNS)


def write(con, result, baseline=None, gate=None):
    return store.write_results(
        con,
        result,
        make_baseline() if baseline is None else baseline,
        make_gate() if gate is None else gate,
        git_commit="abc1234",
        data_end=date(2026, 1, 15),
    )


@pytest.fixture
def con():
    connection = duckdb.connect(":memory:")
    yield connection
    connection.close()


def test_write_creates_tables_and_replaces(con):
    first = write(con, make_result("AAAA"))
    second = write(con, make_result("BBBB"))
    assert first != second

    # Latest run wins: only the second run's rows are left, in every table.
    for table in store.TABLES:
        run_ids = con.execute(
            f"SELECT DISTINCT run_id FROM backtest.{table}"
        ).fetchall()
        assert run_ids == [(second,)], table
    assert con.execute("SELECT ticker FROM backtest.trades").fetchall() == [("BBBB",)]
    assert con.execute("SELECT ticker FROM backtest.skips").fetchall() == [("BBBB",)]
    assert con.execute("SELECT count(*) FROM backtest.chance_baseline").fetchone() == (
        2,
    )


def test_run_row_has_metadata_and_coverage(con):
    run_id = write(con, make_result())
    row = con.execute(
        "SELECT run_id, git_commit, data_end, stocks_tested, delisted_included,"
        " delisted_without_prices, board_history_unknown, grid_sizes, run_at"
        " FROM backtest.runs"
    ).fetchone()
    assert row[:7] == (run_id, "abc1234", date(2026, 1, 15), 3, 1, 2, 1)
    assert '"ma_cross"' in row[7]  # grid sizes per strategy, as JSON text
    assert row[8] is not None


def test_nullable_columns_survive(con):
    write(con, make_result())
    assert con.execute(
        "SELECT exit_signal_date, exit_date FROM backtest.trades"
    ).fetchone() == (None, date(2026, 1, 8))
    assert con.execute(
        "SELECT params_key, tune_mean_net FROM backtest.fold_params"
    ).fetchone() == (None, None)


def test_write_rolls_back_on_error(con):
    first = write(con, make_result("AAAA"))
    broken = make_result("BBBB")
    # A frame that fails halfway through the write: the later tables already
    # replaced their rows by then, so the rollback has real work to undo.
    broken.skips = broken.skips.drop(columns=["liquidity"])
    with pytest.raises(duckdb.Error):
        write(con, broken)

    # The connection is usable again and the first run is untouched.
    for table in store.TABLES:
        run_ids = con.execute(
            f"SELECT DISTINCT run_id FROM backtest.{table}"
        ).fetchall()
        assert run_ids == [(first,)], table
    assert con.execute("SELECT ticker FROM backtest.trades").fetchall() == [("AAAA",)]


def test_empty_baseline_and_trades_are_fine(con):
    result = make_result()
    result.trades = result.trades.iloc[0:0]
    baseline = make_baseline().iloc[0:0]
    write(con, result, baseline)
    assert con.execute("SELECT count(*) FROM backtest.trades").fetchone() == (0,)


def test_old_table_schema_is_replaced(con):
    """A table left by an older version (other columns) must not strand the write."""
    con.execute("CREATE SCHEMA backtest")
    con.execute("CREATE TABLE backtest.trades (run_id VARCHAR, old_column INTEGER)")
    con.execute("INSERT INTO backtest.trades VALUES ('old', 1)")
    run_id = write(con, make_result("AAAA"))
    columns = [r[0] for r in con.execute("DESCRIBE backtest.trades").fetchall()]
    assert columns == ["run_id", *store.TRADES]
    assert con.execute("SELECT run_id, ticker FROM backtest.trades").fetchall() == [
        (run_id, "AAAA")
    ]


class RollbackFails:
    """Connection wrapper whose ROLLBACK raises, like a lost connection."""

    def __init__(self, real):
        self.real = real

    def execute(self, sql, *args):
        if sql == "ROLLBACK":
            raise RuntimeError("connection lost")
        return self.real.execute(sql, *args)

    def __getattr__(self, name):
        return getattr(self.real, name)


def test_failed_rollback_does_not_mask_the_original_error(con):
    broken = make_result("BBBB")
    broken.skips = broken.skips.drop(columns=["liquidity"])
    # The error the caller sees is the write failure, not the rollback failure.
    with pytest.raises(duckdb.Error):
        write(RollbackFails(con), broken)


def test_rule_gate_is_stored_with_nulls(con):
    write(con, make_result())
    row = con.execute(
        "SELECT strategy, on_trial, random_high_mean_net, random_high_day_mean_net,"
        " passes, fail_reason FROM backtest.rule_gate"
    ).fetchone()
    assert row[:5] == ("ma_cross", False, None, 0.02, False)
    assert row[5].startswith("only 0 test years")
    write(con, make_result(), gate=make_gate(passes=True, fail_reason=None))
    rows = con.execute("SELECT passes, fail_reason FROM backtest.rule_gate").fetchall()
    assert rows == [(True, None)]
