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


# --- the redesign: why it fired, every past trade, what became of each signal --


def test_digest_is_late(edited_db):
    path, run = edited_db
    run(
        "INSERT INTO signals.digests VALUES"
        " ('2026-12-03', NULL, 1, true, 'a'), ('2026-12-04', NULL, 1, false, 'b')"
    )
    cur = attach(path)
    assert queries.digest_is_late(cur, date(2026, 12, 3))
    assert not queries.digest_is_late(cur, date(2026, 12, 4))


def test_index_move(cur):
    move = queries.index_move(cur)
    assert (move["date"], move["close"]) == (date(2026, 12, 4), 7090)
    assert move["change"] == pytest.approx(7090 / 7040 - 1)


def test_index_move_skips_a_missing_newest_close(edited_db):
    # The newest IHSG row can have no close until a later run fills it.
    path, run = edited_db
    run(
        "UPDATE marts.fct_daily_price SET close_traded = NULL"
        " WHERE ticker = 'IHSG' AND date = '2026-12-04'"
    )
    cur = attach(path)
    move = queries.index_move(cur)
    assert (move["date"], move["close"]) == (date(2026, 12, 1), 7040)
    assert move["change"] is None  # nothing earlier to compare with
    assert queries.data_end(cur) == date(2026, 12, 4)  # the day itself still counts


def test_index_move_without_any_close(edited_db):
    path, run = edited_db
    run("DELETE FROM marts.fct_daily_price WHERE ticker = 'IHSG'")
    assert queries.index_move(attach(path)) is None


def test_today_rows_carry_what_the_cards_show(cur):
    row = queries.today_rows(cur, date(2026, 12, 4)).iloc[0]
    assert row["company_name"] == "Alpha Tbk"
    assert row["params_json"] == '{"fast": 5, "slow": 20}'


def test_signal_prices_only_for_the_day_and_never_later(edited_db):
    path, run = edited_db
    run(
        "INSERT INTO marts.fct_signal (strategy, ticker, signal_date, status)"
        " VALUES ('donchian', 'AAAA', '2026-12-01', 'signalled')"
    )
    frame = queries.signal_prices(attach(path), date(2026, 12, 1))
    # AAAA has bars on 1, 2 and 3 Dec; only those up to the signal day count.
    assert list(zip(frame["ticker"], frame["date"])) == [("AAAA", date(2026, 12, 1))]
    assert {"volume", "adj_high", "adj_close", "close_traded", "return_1d"} <= set(
        frame.columns
    )
    # On 4 Dec only AAAA is new; BBBB (exit) has no prices to load.
    assert set(queries.signal_prices(attach(path), date(2026, 12, 4))["ticker"]) == {
        "AAAA"
    }


def test_past_returns_cover_todays_pairs_closed_trades_only(cur):
    frame = queries.past_returns(cur)
    got = sorted(zip(frame["strategy"], frame["ticker"], frame["net_return"]))
    # The open_at_end trade (0.50) has no real exit, and ma_cross on BBBB has
    # only a closed live signal, so neither is here.
    assert got == [
        ("donchian", "AAAA", 0.05),
        ("ma_cross", "AAAA", -0.02),
        ("ma_cross", "AAAA", 0.10),
    ]


def test_recent_results(edited_db):
    path, run = edited_db
    run(
        "INSERT INTO marts.fct_signal (strategy, ticker, signal_date, status,"
        " not_filled_reason, exit_date, net_return) VALUES"
        " ('ma_cross', 'NEW', '2026-11-05', 'closed', NULL, '2026-12-03', 0.07),"
        " ('ma_cross', 'OLD', '2026-10-05', 'closed', NULL, '2026-11-02', 0.01),"
        " ('ma_cross', 'ARA', '2026-12-02', 'not_filled', 'ara_no_fill', NULL, NULL),"
        " ('ma_cross', 'EST', '2026-12-02', 'not_filled', 'liquidity_estimate',"
        "  NULL, NULL)"
    )
    frame = queries.recent_results(attach(path), date(2026, 12, 4))
    # Newest first; EST was never sent, OLD closed more than two weeks ago.
    assert list(frame["ticker"]) == ["NEW", "ARA"]


def test_prices_carry_volume_and_adjusted_prices(cur):
    frame = queries.prices(cur, "AAAA", None)
    assert frame["volume"].iloc[0] == 1000
    assert {"adj_close", "adj_high", "return_1d"} <= set(frame.columns)


def test_signal_counts(edited_db):
    path, run = edited_db
    run(
        "INSERT INTO marts.fct_signal (strategy, ticker, status, not_filled_reason)"
        " VALUES ('ma_cross', 'ARA', 'not_filled', 'ara_no_fill'),"
        " ('ma_cross', 'EST', 'not_filled', 'zero_lots_estimate')"
    )
    counts = queries.signal_counts(attach(path))
    # EST was never sent, so it is not counted at all.
    assert counts == {
        "sent": 7,
        "waiting": 2,
        "not_filled": 1,
        "held": 2,
        "closed": 2,
    }


def test_held_positions_and_closed_trades(cur):
    held = queries.held_positions(cur)
    assert list(held["ticker"]) == ["AAAA", "BBBB"]
    assert {"params_json", "days_held", "return_to_date"} <= set(held.columns)
    closed = queries.closed_trades(cur)
    assert list(closed["net_return"]) == [0.10, -0.05]  # newest exit first
    assert list(closed["mean_net"]) == [0.02, 0.04]


def test_strategy_summary_spread_and_luck_range(cur):
    frame = queries.strategy_summary(cur).set_index("strategy")
    ma = frame.loc["ma_cross"]
    assert ma["trades"] == 3  # closed ones only
    assert ma["win_rate"] == pytest.approx(2 / 3)
    assert ma["median_net"] == pytest.approx(0.03)
    assert (ma["luck_low"], ma["luck_high"], ma["luck_repeats"]) == (3, 5, 2)
    assert ma["pairs_enough_trades"] == 2
    assert frame.loc["donchian"]["pairs_enough_trades"] == 0


def test_new_queries_without_signal_tables(edited_db):
    path, run = edited_db
    run("DROP TABLE marts.fct_signal", "DROP TABLE signals.digests")
    cur = attach(path)
    day = date(2026, 12, 4)
    assert queries.past_returns(cur).empty
    assert queries.signal_prices(cur, day).empty
    assert queries.recent_results(cur, day).empty
    assert queries.held_positions(cur).empty
    assert queries.closed_trades(cur).empty
    assert queries.signal_counts(cur)["sent"] == 0
    assert not queries.digest_is_late(cur, day)


# --- results per year, and whether a good record carries over -------------------


def add_trades(run, ticker: str, year: int, returns: list[float], month: int = 1):
    """Closed ma_cross trades of one stock, all bought and sold in `month`."""
    for i, value in enumerate(returns):
        run(
            "INSERT INTO marts.fct_backtest_trade (strategy, ticker, entry_date,"
            " exit_date, exit_reason, net_return) VALUES ('ma_cross',"
            f" '{ticker}', '{year}-{month:02d}-{i + 1:02d}',"
            f" '{year}-{month:02d}-{i + 8:02d}', 'signal', {value})"
        )


def test_yearly_results(cur):
    frame = queries.yearly_results(cur)
    ma = frame[frame["strategy"] == "ma_cross"]
    # Closed trades only: the open_at_end one of 2026 has no result yet.
    assert list(zip(ma["year"], ma["trades"])) == [(2025, 3)]
    assert ma["mean_net"].iloc[0] == pytest.approx(0.11 / 3)


def test_record_check_judges_on_earlier_years_only(edited_db):
    path, run = edited_db
    run("DELETE FROM marts.fct_backtest_trade")
    add_trades(run, "GOOD", 2023, [0.10] * 5)
    add_trades(run, "POOR", 2023, [-0.10] * 5)
    add_trades(run, "FEW", 2023, [0.10] * 4)  # too few trades to judge
    # The year after turns out the other way round.
    add_trades(run, "GOOD", 2024, [-0.03, -0.05])
    add_trades(run, "POOR", 2024, [0.02])
    add_trades(run, "FEW", 2024, [0.50])
    frame = queries.record_check(attach(path))
    [row] = list(frame.itertuples())
    assert (row.strategy, row.year) == ("ma_cross", 2024)
    assert (row.good_trades, row.poor_trades) == (2, 1)
    assert row.good_mean == pytest.approx(-0.04)
    assert row.poor_mean == pytest.approx(0.02)


def test_record_check_ignores_a_trade_still_open_at_new_year(edited_db):
    path, run = edited_db
    run("DELETE FROM marts.fct_backtest_trade")
    add_trades(run, "EDGE", 2023, [0.10] * 4)
    # Bought in 2023 but sold in 2024: on 1 January its result was not known.
    run(
        "INSERT INTO marts.fct_backtest_trade (strategy, ticker, entry_date,"
        " exit_date, exit_reason, net_return) VALUES"
        " ('ma_cross', 'EDGE', '2023-12-20', '2024-01-15', 'signal', 0.10)"
    )
    add_trades(run, "EDGE", 2024, [0.01], month=2)
    assert queries.record_check(attach(path)).empty


def test_yearly_queries_without_backtest_tables(edited_db):
    path, run = edited_db
    run("DROP TABLE backtest.runs")
    cur = attach(path)
    assert queries.yearly_results(cur).empty
    assert queries.record_check(cur).empty


# --- the rule gate and the rules on trial -------------------------------------


def test_rule_gate_reads_the_run_behind_the_marts(trial_db):
    gate = queries.rule_gate(attach(trial_db)).set_index("strategy")
    assert gate["passes"].to_dict() == {
        "donchian": True,
        "ma_cross": False,  # true in the older run r1
        "rsi_weak_market": True,
        "volume_spike_calm": False,
    }
    assert gate.loc["ma_cross", "fail_reason"] == "good in 2 of 4 years, needs 3"
    assert gate["on_trial"].sum() == 2


def test_trial_start_is_the_first_snapshot(trial_db):
    assert queries.trial_start(attach(trial_db)) == date(2026, 11, 15)


def test_trial_results_compare_like_with_like(trial_db):
    got = queries.trial_results(attach(trial_db))
    assert list(got.columns) == queries.TRIAL_RESULT_COLUMNS
    trial = got[got["kind"] == "trial"].iloc[0]
    assert trial["strategy"] == "rsi_weak_market"
    # GGGG was rejected by the liquidity estimate, so it never was a signal.
    assert (trial["signals"], trial["held"], trial["closed"]) == (6, 1, 3)
    assert trial["win_rate"] == pytest.approx(2 / 3)
    assert trial["mean_net"] == pytest.approx(0.10 / 3)
    assert trial["day_mean_net"] == pytest.approx((0.07 - 0.04) / 2)
    # 7000 -> 7700 for all three: never the close of the buying or selling day,
    # and the missing close of 16 November is skipped.
    assert trial["ihsg_mean"] == pytest.approx(0.10)

    live = got[got["kind"] == "live"].set_index("strategy")
    # Only signals from after 15 November: the two older closed trades are out.
    assert live.loc["ma_cross", "closed"] == 1
    assert live.loc["ma_cross", "mean_net"] == pytest.approx(0.02)
    assert live.loc["ma_cross", "signals"] == 3
    assert live.loc["donchian", "held"] == 2
    assert pd.isna(live.loc["donchian", "mean_net"])


def test_missing_gate_and_trial_tables_give_empty_answers(cur):
    assert queries.rule_gate(cur).empty
    assert "passes" in queries.rule_gate(cur).columns
    assert queries.trial_start(cur) is None
    assert queries.trial_results(cur).empty
    assert list(queries.trial_results(cur).columns) == queries.TRIAL_RESULT_COLUMNS


def test_trial_results_between_the_backtest_and_the_first_trial_evening(trial_db):
    with duckdb.connect(str(trial_db)) as con:
        con.execute("DROP TABLE marts.fct_trial_signal")
    cur = attach(trial_db)
    assert queries.trial_start(cur) == date(2026, 11, 15)
    assert queries.trial_results(cur).empty


def test_pair_stats_never_calls_a_new_rule_qualified(trial_db):
    stats = queries.pair_stats(attach(trial_db), "AAAA").set_index("strategy")
    reasons = stats["qualification_reason"]
    assert reasons["volume_spike_calm"] == "new rule under test"
    assert reasons["rsi_weak_market"] == "too few trades (<15)"
    assert reasons["ma_cross"] == "qualified"


def test_trial_results_without_any_live_signal_table(trial_db):
    with duckdb.connect(str(trial_db)) as con:
        con.execute("DROP TABLE marts.fct_signal")
    got = queries.trial_results(attach(trial_db))
    assert got["kind"].tolist() == ["trial"]
    assert got["closed"].tolist() == [3]


# --- the portfolio simulation ---------------------------------------------------


def test_portfolio_results_of_the_run_on_show(portfolio_db):
    results = queries.portfolio_results(attach(portfolio_db))
    assert list(results.columns) == queries.PORTFOLIO_COLUMNS
    assert len(results) == 5 * 13
    main = results[results["is_main"]].set_index(["portfolio", "period"])
    assert main.loc[("digest", "since_digest"), "final_best"] == 96_000_000
    assert main.loc[("digest", "since_digest"), "start_date"] == date(2025, 9, 1)


def test_portfolio_daily_is_one_line(portfolio_db):
    daily = queries.portfolio_daily(
        attach(portfolio_db), "digest", "since_digest", 10_000_000
    )
    assert list(daily["date"]) == [date(2026, 12, 3), date(2026, 12, 4)]
    assert list(daily["best"]) == [10_000_000, 9_600_000]


def test_portfolios_are_empty_without_tables(cur):
    assert queries.portfolio_results(cur).empty
    assert "verdict" in queries.portfolio_results(cur).columns
    daily = queries.portfolio_daily(cur, "digest", "since_digest", 100_000_000)
    assert daily.empty


def test_portfolios_of_another_run_are_not_shown(portfolio_db):
    with duckdb.connect(str(portfolio_db)) as con:
        con.execute("UPDATE backtest.portfolio_results SET run_id = 'r1'")
        con.execute("UPDATE backtest.portfolio_daily SET run_id = 'r1'")
    cur = attach(portfolio_db)
    assert queries.portfolio_results(cur).empty
    assert queries.portfolio_daily(cur, "digest", "since_digest", 100_000_000).empty


def test_data_version_changes_with_a_new_simulation(portfolio_db):
    def version():
        return queries.data_version(attach(portfolio_db))

    first = version()
    assert first == version()
    with duckdb.connect(str(portfolio_db)) as con:
        con.execute("UPDATE backtest.portfolio_results SET run_id = 'r3'")
    second = version()
    assert second != first
    with duckdb.connect(str(portfolio_db)) as con:
        con.execute("UPDATE marts.fct_strategy_performance SET run_id = 'r3'")
    assert version() not in (first, second)


def test_data_version_works_without_a_simulation(cur):
    assert queries.data_version(cur)[0] == queries.data_end(cur)
