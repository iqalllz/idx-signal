import shutil
from datetime import date
from pathlib import Path

import duckdb
import pandas as pd
import pytest
import yaml

import queries

ROOT = Path(__file__).resolve().parents[2]


def attach(path: Path):
    """A cursor like the dashboard's: the database attached read-only as idx."""
    con = duckdb.connect()
    con.execute(f"ATTACH '{path}' AS idx (READ_ONLY)")
    return con.cursor()


@pytest.fixture
def cur(fixture_db):
    return attach(fixture_db)


@pytest.fixture
def edited_db(fixture_db, tmp_path):
    """A copy of the fixture to change: returns (path, function running SQL on it)."""
    path = tmp_path / "copy.duckdb"
    shutil.copy(fixture_db, path)

    def run(*statements):
        con = duckdb.connect(str(path))
        for statement in statements:
            con.execute(statement)
        con.close()

    return path, run


def test_min_pair_trades_matches_dbt_var():
    project = yaml.safe_load((ROOT / "transform" / "dbt_project.yml").read_text())
    assert queries.MIN_PAIR_TRADES == project["vars"]["min_pair_trades"]
    assert queries.LIVE_MIN_TRADES == 10


def test_data_end_is_latest_index_day(cur):
    assert queries.data_end(cur) == date(2026, 12, 4)


def test_latest_digest_day(edited_db):
    path, run = edited_db
    # [RF 3] no digests yet
    assert queries.latest_digest_day(attach(path)) is None
    run(
        "INSERT INTO signals.digests VALUES"
        " ('2026-12-03', NULL, 1, false, 'a'), ('2026-12-04', NULL, 1, false, 'b')"
    )
    assert queries.latest_digest_day(attach(path)) == date(2026, 12, 4)


def test_companies_exclude_the_index(cur):
    # The fixture's dim_company has an IHSG row on purpose: the query filters
    # it out by ticker, whatever the universe file holds.
    frame = queries.companies(cur)
    assert list(frame.columns) == [
        "ticker",
        "name",
        "board",
        "is_delisted",
        "is_special_monitoring",
    ]
    assert list(frame["ticker"]) == ["A'B", "AAAA", "BBBB"]
    beta = frame[frame["ticker"] == "BBBB"].iloc[0]
    assert (beta["name"], beta["board"]) == ("Beta Tbk", "Pengembangan")
    assert beta["is_delisted"] and beta["is_special_monitoring"]


def test_today_rows_sections_and_order(cur):
    frame = queries.today_rows(cur, date(2026, 12, 4))
    assert list(frame.columns) == queries.TODAY_COLUMNS
    # new first, then exit, then open; the signal of 3 Dec is not "new" today
    assert list(zip(frame["section"], frame["ticker"], frame["strategy"])) == [
        ("new", "AAAA", "ma_cross"),
        ("exit", "BBBB", "donchian"),
        ("open", "AAAA", "donchian"),
    ]
    exit_row = frame.iloc[1]
    assert exit_row["days_held"] == 3
    assert exit_row["return_to_date"] == pytest.approx(0.04)
    assert exit_row["liquidity_label"] == "thin"
    assert exit_row["oos_trades"] == 16
    assert exit_row["win_rate"] == pytest.approx(0.5)
    assert exit_row["mean_net"] == pytest.approx(0.01)


def test_prices_traded_values_and_gap_day(cur):
    frame = queries.prices(cur, "AAAA", None)
    assert list(frame["date"]) == [date(2026, 12, d) for d in (1, 2, 3)]
    assert list(frame["has_trade"]) == [True, False, True]
    assert list(frame["close_traded"].iloc[[0, 2]]) == [105, 118]
    assert pd.isna(frame["close_traded"].iloc[1])
    assert list(queries.prices(cur, "AAAA", date(2026, 12, 3))["date"]) == [
        date(2026, 12, 3)
    ]


def test_prices_of_unknown_ticker_is_empty(cur):
    # [RF 1]
    assert queries.prices(cur, "ZZZZ", None).empty


def test_backtest_trades_oldest_first(cur):
    frame = queries.backtest_trades(cur, "AAAA")
    assert list(frame.columns) == [
        "strategy",
        "params_key",
        "fold",
        "entry_date",
        "entry_price",
        "exit_date",
        "exit_price",
        "exit_reason",
        "net_return",
    ]
    assert list(frame["entry_date"]) == [
        date(2025, 1, 6),
        date(2025, 3, 3),
        date(2025, 4, 1),
        date(2026, 11, 30),
    ]
    assert frame["exit_date"].iloc[3] is None
    assert list(frame["net_return"]) == [-0.02, 0.10, 0.05, 0.50]


def test_stock_without_trades_has_no_trades_or_pairs(cur):
    # [RF 2], and a quote in the ticker travels as a parameter
    assert queries.backtest_trades(cur, "A'B").empty
    assert queries.pair_stats(cur, "A'B").empty
    assert queries.live_signals(cur, "A'B").empty
    assert queries.prices(cur, "A'B", None).empty


def test_live_signals_newest_first(cur):
    frame = queries.live_signals(cur, "AAAA")
    assert list(frame["signal_date"]) == [
        date(2026, 12, 4),
        date(2026, 12, 3),
        date(2026, 11, 20),
        date(2026, 11, 1),
    ]
    assert list(frame["status"]) == ["signalled", "signalled", "open", "closed"]


def test_pair_stats_reasons(cur):
    frame = queries.pair_stats(cur, "AAAA")
    reasons = dict(zip(frame["strategy"], frame["qualification_reason"]))
    assert reasons == {
        "bollinger": "strategy not profitable overall",
        "donchian": "too few trades (<15)",
        "ma_cross": "qualified",
        "rsi_reversion": "mean return not above 0",
    }
    assert "trades" in frame.columns and "may_signal" in frame.columns


def test_live_vs_backtest(cur):
    frame = queries.live_vs_backtest(cur).set_index("strategy")
    assert list(frame.columns) == queries.LIVE_VS_BACKTEST_COLUMNS[1:]
    assert "quoted_trades" not in frame.columns
    ma = frame.loc["ma_cross"]
    assert ma["live_closed"] == 2
    assert ma["live_win_rate"] == pytest.approx(0.5)
    assert ma["live_mean_net"] == pytest.approx(0.025)
    # Each closed live trade counts once, like the live mean:
    # (0.02 + 0.04) / 2 and (0.6 + 0.5) / 2, not weighted by oos_trades.
    assert ma["quoted_mean_net"] == pytest.approx(0.03)
    assert ma["quoted_win_rate"] == pytest.approx(0.55)
    assert ma["open_positions"] == 0
    assert not ma["enough"]
    donchian = frame.loc["donchian"]
    assert donchian["live_closed"] == 0
    assert donchian["open_positions"] == 2
    assert pd.isna(donchian["live_mean_net"])
    # Quoted figures cover the same closed rows as the live ones: none here.
    assert pd.isna(donchian["quoted_mean_net"])


def test_quoted_figures_skip_rows_where_they_are_missing(edited_db):
    path, run = edited_db
    # One closed ma_cross row has no win_rate: the quoted win rate is the
    # other row's alone, and the quoted mean still uses both rows.
    run("UPDATE marts.fct_signal SET win_rate = NULL WHERE ticker = 'BBBB'")
    ma = queries.live_vs_backtest(attach(path)).set_index("strategy").loc["ma_cross"]
    assert ma["quoted_win_rate"] == pytest.approx(0.6)
    assert ma["quoted_mean_net"] == pytest.approx(0.03)


def test_enough_closed_live_trades(edited_db):
    path, run = edited_db
    run(
        "INSERT INTO marts.fct_signal (strategy, ticker, status, net_return,"
        " oos_trades, win_rate, mean_net) SELECT 'ma_cross', 'AAAA', 'closed',"
        " 0.01, 20, 0.6, 0.02 FROM range(8)"
    )
    frame = queries.live_vs_backtest(attach(path)).set_index("strategy")
    assert frame.loc["ma_cross"]["live_closed"] == 10
    assert frame.loc["ma_cross"]["enough"]


def test_runs_consistent_and_mismatch(edited_db):
    path, run = edited_db
    assert queries.runs_consistent(attach(path))
    run("DELETE FROM backtest.runs WHERE run_id = 'r2'")
    cur = attach(path)
    assert not queries.runs_consistent(cur)
    # backtest.* tables of another run are never mixed in
    assert queries.coverage(cur).empty
    summary = queries.strategy_summary(cur).set_index("strategy")
    assert summary["grid_size"].isna().all()  # no runs row to read it from
    assert summary.loc["ma_cross"]["chance_pairs"] == pytest.approx(4)


def test_strategy_summary(cur):
    frame = queries.strategy_summary(cur).set_index("strategy")
    assert list(frame.index) == ["bollinger", "donchian", "ma_cross", "rsi_reversion"]
    ma = frame.loc["ma_cross"]
    # closed trades only: (0.10 - 0.02 + 0.03) / 3; the open_at_end 0.50 is left out
    assert ma["pooled_mean_net"] == pytest.approx(0.11 / 3)
    assert (ma["pairs_tested"], ma["pairs_qualified"], ma["pairs_may_signal"]) == (
        2,
        1,
        1,
    )
    assert ma["strategy_qualified"]
    assert ma["chance_pairs"] == pytest.approx(4)  # newest run only
    assert ma["grid_size"] == 12
    assert frame.loc["donchian"]["grid_size"] == 6
    assert pd.isna(frame.loc["bollinger"]["grid_size"])
    assert pd.isna(frame.loc["bollinger"]["pooled_mean_net"])
    # bollinger's AAAA pair passes the pair rule (the rule chance is measured
    # with), but the strategy is not profitable overall, so it may not signal.
    bollinger = frame.loc["bollinger"]
    assert (bollinger["pairs_qualified"], bollinger["pairs_may_signal"]) == (1, 0)
    assert not bollinger["strategy_qualified"]


def test_strategy_summary_columns(cur):
    assert list(queries.strategy_summary(cur).columns) == queries.SUMMARY_COLUMNS


def test_fold_params_live_last(cur):
    frame = queries.fold_params(cur)
    assert list(zip(frame["strategy"], frame["fold"], frame["params_key"])) == [
        ("donchian", "2025", "p2"),
        ("ma_cross", "2024", "p9"),
        ("ma_cross", "2025", "p0"),
        ("ma_cross", "live", "p1"),
    ]


def test_coverage_is_the_newest_run(cur):
    frame = queries.coverage(cur)
    assert len(frame) == 1
    row = frame.iloc[0]
    assert row["data_end"] == date(2026, 12, 4)
    assert (
        row["stocks_tested"],
        row["delisted_included"],
        row["delisted_without_prices"],
        row["board_history_unknown"],
    ) == (917, 31, 82, 1)


def test_missing_signal_tables_give_empty_frames(edited_db):
    path, run = edited_db
    run("DROP TABLE marts.fct_signal", "DROP TABLE signals.digests")
    cur = attach(path)
    assert queries.latest_digest_day(cur) is None
    today = queries.today_rows(cur, date(2026, 12, 4))
    assert today.empty and list(today.columns) == queries.TODAY_COLUMNS
    live = queries.live_signals(cur, "AAAA")
    assert live.empty and list(live.columns) == queries.SIGNAL_COLUMNS
    compare = queries.live_vs_backtest(cur)
    assert compare.empty and list(compare.columns) == queries.LIVE_VS_BACKTEST_COLUMNS


@pytest.mark.parametrize(
    "table",
    [
        "backtest.runs",
        "backtest.chance_baseline",
        "backtest.fold_params",
        "marts.fct_strategy_performance",
        "marts.fct_backtest_trade",
    ],
)
def test_missing_backtest_tables_give_empty_frames(edited_db, table):
    # A share before the first monthly backtest has no backtest.* tables.
    path, run = edited_db
    run(f"DROP TABLE {table}")
    cur = attach(path)
    summary = queries.strategy_summary(cur)
    assert summary.empty and list(summary.columns) == queries.SUMMARY_COLUMNS
    assert queries.fold_params(cur).empty
    assert queries.coverage(cur).empty
    assert not queries.runs_consistent(cur)


def test_dates_are_python_dates(cur):
    value = queries.backtest_trades(cur, "AAAA")["entry_date"].iloc[0]
    assert type(value) is date
