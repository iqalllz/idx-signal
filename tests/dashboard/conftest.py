"""Test setup for the dashboard.

Streamlit runs `dashboard/app.py` with `dashboard/` as the script directory, so
the modules import each other as top-level names (`import common`). Putting the
same folder on sys.path lets the tests import them exactly the same way.
"""

import shutil
import sys
from pathlib import Path

import duckdb
import pytest
import streamlit as st

DASHBOARD_DIR = Path(__file__).resolve().parents[2] / "dashboard"
sys.path.insert(0, str(DASHBOARD_DIR))

# Hand-written column lists for the tables the dashboard reads. Later tasks
# add the columns and rows they need. Types are kept simple on purpose.
TABLES = {
    "marts.dim_company": (
        "ticker VARCHAR, name VARCHAR, sector VARCHAR, board VARCHAR,"
        " is_delisted BOOLEAN, is_special_monitoring BOOLEAN"
    ),
    "marts.fct_daily_price": (
        "ticker VARCHAR, date DATE, trading_day_index INTEGER, is_index BOOLEAN,"
        " open DOUBLE, high DOUBLE, low DOUBLE, close DOUBLE, volume BIGINT,"
        " value_traded DOUBLE, has_trade BOOLEAN, open_traded DOUBLE,"
        " high_traded DOUBLE, low_traded DOUBLE, close_traded DOUBLE,"
        " adj_high DOUBLE, adj_low DOUBLE, adj_close DOUBLE, return_1d DOUBLE"
    ),
    "marts.fct_signal": (
        "signal_id VARCHAR, strategy VARCHAR, ticker VARCHAR, params_key VARCHAR,"
        " params_json VARCHAR, snapshot_data_end DATE, signal_date DATE,"
        " status VARCHAR, not_filled_reason VARCHAR, entry_date DATE,"
        " entry_price DOUBLE, shares BIGINT, exit_signal_date DATE,"
        " exit_reason VARCHAR, exit_date DATE, exit_price DOUBLE,"
        " net_return DOUBLE, holding_days INTEGER, est_adv_share DOUBLE,"
        " liquidity_label VARCHAR, oos_trades INTEGER, win_rate DOUBLE,"
        " mean_net DOUBLE, company_name VARCHAR, board VARCHAR,"
        " position_value_idr DOUBLE, last_close DOUBLE, return_to_date DOUBLE,"
        " days_held INTEGER"
    ),
    "marts.fct_strategy_performance": (
        "run_id VARCHAR, strategy VARCHAR, ticker VARCHAR, trades INTEGER,"
        " win_rate DOUBLE, mean_net DOUBLE, median_net DOUBLE,"
        " total_compounded DOUBLE, max_drawdown DOUBLE, exposure_pct DOUBLE,"
        " buy_and_hold_return DOUBLE, ihsg_return DOUBLE, pair_qualified BOOLEAN,"
        " strategy_qualified BOOLEAN, board_history_unknown BOOLEAN,"
        " may_signal BOOLEAN"
    ),
    "marts.fct_backtest_trade": (
        "run_id VARCHAR, strategy VARCHAR, fold VARCHAR, params_key VARCHAR,"
        " ticker VARCHAR, entry_date DATE, entry_price DOUBLE, exit_date DATE,"
        " exit_price DOUBLE, exit_reason VARCHAR, holding_days INTEGER,"
        " gross_return DOUBLE, net_return DOUBLE, board VARCHAR"
    ),
    "backtest.runs": (
        "run_id VARCHAR, run_at TIMESTAMP, data_end DATE, grid_sizes VARCHAR,"
        " stocks_tested INTEGER, delisted_included INTEGER,"
        " delisted_without_prices INTEGER, board_history_unknown INTEGER"
    ),
    "backtest.fold_params": (
        "run_id VARCHAR, strategy VARCHAR, fold VARCHAR, params_key VARCHAR,"
        " sets_tried INTEGER, sets_eligible INTEGER, tune_trades INTEGER,"
        " tune_mean_net DOUBLE"
    ),
    "backtest.chance_baseline": (
        "run_id VARCHAR, strategy VARCHAR, repeat INTEGER, pairs_qualified INTEGER"
    ),
    "signals.digests": (
        "trading_date DATE, sent_at TIMESTAMP, message_count INTEGER,"
        " late BOOLEAN, text VARCHAR"
    ),
}


# Rows with known answers; test_queries.py asserts exact results from them.
#   AAAA / BBBB / A'B are stocks (BBBB delisted, on special monitoring; A'B has
#   a quote in its ticker and no trades); IHSG is the index.
ROWS = [
    """INSERT INTO marts.dim_company VALUES
        ('AAAA', 'Alpha Tbk', 'Tech', 'Utama', false, false),
        ('BBBB', 'Beta Tbk', 'Energy', 'Pengembangan', true, true),
        ('A''B', 'Quote Tbk', 'Tech', 'Utama', false, false),
        ('IHSG', 'IHSG', NULL, NULL, false, false)""",
    # AAAA has no trade on 2 Dec; the index runs one day longer than any stock.
    """INSERT INTO marts.fct_daily_price
        (ticker, date, is_index, has_trade, open_traded, high_traded, low_traded,
         close_traded) VALUES
        ('AAAA', '2026-12-01', false, true, 100, 110, 95, 105),
        ('AAAA', '2026-12-02', false, false, NULL, NULL, NULL, NULL),
        ('AAAA', '2026-12-03', false, true, 105, 120, 100, 118),
        ('IHSG', '2026-12-01', true, true, 7000, 7050, 6990, 7040),
        ('IHSG', '2026-12-04', true, true, 7040, 7100, 7030, 7090)""",
    """INSERT INTO marts.fct_signal
        (strategy, ticker, params_key, signal_date, status, exit_signal_date,
         liquidity_label, net_return, days_held, return_to_date, oos_trades,
         win_rate, mean_net) VALUES
        ('ma_cross', 'AAAA', 'p1', '2026-12-04', 'signalled', NULL,
         'liquid', NULL, NULL, NULL, 20, 0.6, 0.02),
        ('ma_cross', 'AAAA', 'p1', '2026-12-03', 'signalled', NULL,
         'liquid', NULL, NULL, NULL, 20, 0.6, 0.02),
        ('donchian', 'BBBB', 'p2', '2026-12-01', 'exit_signalled', '2026-12-04',
         'thin', NULL, 3, 0.04, 16, 0.5, 0.01),
        ('donchian', 'AAAA', 'p2', '2026-11-20', 'open',  NULL,
         'liquid', NULL, 9, -0.02, 16, 0.5, 0.01),
        ('ma_cross', 'AAAA', 'p1', '2026-11-01', 'closed', NULL,
         'liquid', 0.10, 5, 0.10, 20, 0.6, 0.02),
        ('ma_cross', 'BBBB', 'p1', '2026-10-01', 'closed', NULL,
         'thin', -0.05, 4, -0.05, 30, 0.5, 0.04)""",
    # The parameters travel with each signal; the pages explain the rule from them.
    """UPDATE marts.fct_signal SET
        company_name = CASE ticker WHEN 'AAAA' THEN 'Alpha Tbk' ELSE 'Beta Tbk' END,
        params_json = CASE strategy WHEN 'ma_cross' THEN '{"fast": 5, "slow": 20}'
            ELSE '{"n": 20, "m": 5}' END""",
    """UPDATE marts.fct_daily_price SET volume = 1000, adj_close = close_traded,
        adj_high = high_traded WHERE has_trade""",
    """UPDATE marts.fct_signal SET exit_date = signal_date + 15,
        exit_reason = 'time_stop' WHERE status = 'closed'""",
    # AAAA: one pair per verdict. BBBB: ma_cross 30 trades, may not signal.
    """INSERT INTO marts.fct_strategy_performance
        (run_id, strategy, ticker, trades, win_rate, mean_net, pair_qualified,
         strategy_qualified, may_signal) VALUES
        ('r2', 'ma_cross', 'AAAA', 20, 0.6, 0.02, true, true, true),
        ('r2', 'donchian', 'AAAA', 8, 0.5, 0.05, false, true, false),
        ('r2', 'rsi_reversion', 'AAAA', 20, 0.4, -0.01, false, true, false),
        ('r2', 'bollinger', 'AAAA', 20, 0.5, 0.01, true, false, false),
        ('r2', 'ma_cross', 'BBBB', 30, 0.5, -0.01, false, true, false)""",
    """INSERT INTO marts.fct_backtest_trade
        (run_id, strategy, fold, params_key, ticker, entry_date, entry_price,
         exit_date, exit_price, exit_reason, net_return) VALUES
        ('r2', 'ma_cross', '2025', 'p1', 'AAAA', '2025-03-03', 100,
         '2025-03-10', 110, 'signal', 0.10),
        ('r2', 'ma_cross', '2025', 'p1', 'AAAA', '2025-01-06', 100,
         '2025-01-13', 98, 'time_stop', -0.02),
        ('r2', 'ma_cross', 'live', 'p1', 'AAAA', '2026-11-30', 100,
         NULL, NULL, 'open_at_end', 0.50),
        ('r2', 'ma_cross', '2025', 'p1', 'BBBB', '2025-02-03', 50,
         '2025-02-10', 52, 'signal', 0.03),
        ('r2', 'donchian', '2025', 'p2', 'AAAA', '2025-04-01', 100,
         '2025-04-08', 105, 'signal', 0.05)""",
    # An older run first: the queries must read the newest one only.
    """INSERT INTO backtest.runs VALUES
        ('r1', '2026-11-01 10:00:00', '2026-10-30', '{"ma_cross": 3}', 5, 0, 0, 0),
        ('r2', '2026-12-08 10:00:00', '2026-12-04',
         '{"ma_cross": 12, "donchian": 6}', 917, 31, 82, 1)""",
    """INSERT INTO backtest.fold_params VALUES
        ('r2', 'ma_cross', 'live', 'p1', 12, 5, 40, 0.01),
        ('r2', 'ma_cross', '2025', 'p0', 12, 5, 40, 0.01),
        ('r2', 'ma_cross', '2024', 'p9', 12, 5, 40, 0.01),
        ('r2', 'donchian', '2025', 'p2', 6, 3, 40, 0.01),
        ('r1', 'ma_cross', '2024', 'old', 3, 1, 40, 0.01)""",
    """INSERT INTO backtest.chance_baseline VALUES
        ('r2', 'ma_cross', 1, 3), ('r2', 'ma_cross', 2, 5),
        ('r2', 'donchian', 1, 2), ('r1', 'ma_cross', 1, 99)""",
]


@pytest.fixture(scope="session")
def fixture_db(tmp_path_factory) -> Path:
    """A tiny DuckDB file with the schemas and tables the dashboard reads."""
    path = tmp_path_factory.mktemp("dashboard") / "fixture.duckdb"
    con = duckdb.connect(str(path))
    for schema in ("marts", "backtest", "signals"):
        con.execute(f"CREATE SCHEMA {schema}")
    for table, columns in TABLES.items():
        con.execute(f"CREATE TABLE {table} ({columns})")
    for statement in ROWS:
        con.execute(statement)
    con.close()
    return path


@pytest.fixture(autouse=True)
def clear_streamlit_caches():
    """The connection and query caches are per process; tests must not share them."""
    st.cache_resource.clear()
    st.cache_data.clear()


# What the first backtest with the rule gate and the first trial evenings add. Kept
# apart from TABLES and ROWS: the pages must also work before these tables exist.
TRIAL = [
    """CREATE TABLE backtest.rule_gate (
        run_id VARCHAR, strategy VARCHAR, on_trial BOOLEAN, trades INTEGER,
        signal_days INTEGER, win_rate DOUBLE, mean_net DOUBLE, day_mean_net DOUBLE,
        years_judged INTEGER, years_positive INTEGER, random_p99_mean_net DOUBLE,
        random_p99_day_mean_net DOUBLE, busiest_days_share DOUBLE, passes BOOLEAN,
        fail_reason VARCHAR)""",
    """INSERT INTO backtest.rule_gate
        (run_id, strategy, on_trial, passes, fail_reason) VALUES
        ('r1', 'ma_cross', false, true, NULL),
        ('r2', 'ma_cross', false, false, 'good in 2 of 4 years, needs 3'),
        ('r2', 'donchian', false, true, NULL),
        ('r2', 'rsi_weak_market', true, true, NULL),
        ('r2', 'volume_spike_calm', true, false, 'not better than 99% of random-date runs')""",
    # Both new rules on AAAA: one with a record good enough to signal.
    """INSERT INTO marts.fct_strategy_performance
        (run_id, strategy, ticker, trades, win_rate, mean_net, pair_qualified,
         strategy_qualified, may_signal) VALUES
        ('r2', 'volume_spike_calm', 'AAAA', 20, 0.6, 0.02, true, true, false),
        ('r2', 'rsi_weak_market', 'AAAA', 2, 0.5, 0.05, false, true, false)""",
    "CREATE TABLE signals.trial_snapshot_runs (data_end DATE, pairs INTEGER)",
    """INSERT INTO signals.trial_snapshot_runs VALUES
        ('2026-12-01', 800), ('2026-11-15', 800)""",
    "CREATE TABLE marts.fct_trial_signal AS SELECT * FROM marts.fct_signal LIMIT 0",
    """INSERT INTO marts.fct_trial_signal
        (strategy, ticker, signal_date, status, not_filled_reason, entry_date,
         exit_date, net_return) VALUES
        ('rsi_weak_market', 'AAAA', '2026-11-16', 'closed', NULL,
         '2026-11-17', '2026-11-21', 0.10),
        ('rsi_weak_market', 'BBBB', '2026-11-16', 'closed', NULL,
         '2026-11-17', '2026-11-21', 0.04),
        ('rsi_weak_market', 'CCCC', '2026-11-18', 'closed', NULL,
         '2026-11-19', '2026-11-21', -0.04),
        ('rsi_weak_market', 'DDDD', '2026-11-18', 'open', NULL,
         '2026-11-19', NULL, NULL),
        ('rsi_weak_market', 'EEEE', '2026-12-04', 'signalled', NULL,
         NULL, NULL, NULL),
        ('rsi_weak_market', 'FFFF', '2026-11-16', 'not_filled', 'ara_no_fill',
         NULL, NULL, NULL),
        ('rsi_weak_market', 'GGGG', '2026-11-16', 'not_filled', 'liquidity_estimate',
         NULL, NULL, NULL)""",
    # The index: what counts is the last close before buying and before selling.
    """INSERT INTO marts.fct_daily_price (ticker, date, is_index, adj_close) VALUES
        ('IHSG', '2026-11-13', true, 7000), ('IHSG', '2026-11-16', true, NULL),
        ('IHSG', '2026-11-17', true, 9999), ('IHSG', '2026-11-18', true, 7000),
        ('IHSG', '2026-11-20', true, 7700), ('IHSG', '2026-11-21', true, 1)""",
    # One live trade from after the trial began; the fixture's others are older.
    """INSERT INTO marts.fct_signal
        (strategy, ticker, signal_date, status, entry_date, exit_date, net_return)
        VALUES ('ma_cross', 'BBBB', '2026-11-18', 'closed',
                '2026-11-19', '2026-11-21', 0.02)""",
]


@pytest.fixture
def trial_db(fixture_db, tmp_path) -> Path:
    """The shared fixture plus a sent digest, the rule gate and a running trial."""
    path = tmp_path / "trial.duckdb"
    shutil.copy(fixture_db, path)
    with duckdb.connect(str(path)) as con:
        for statement in TRIAL:
            con.execute(statement)
        con.execute(
            "INSERT INTO signals.digests VALUES"
            " ('2026-12-04', '2026-12-04 19:00:00', 1, false, 'text')"
        )
    return path


# --- the portfolio simulation ---------------------------------------------------

AMOUNTS = (10, 25, 50, 100, 250)  # million rupiah
LIMITS = [(p, n) for p in (5, 10, 20) for n in (1, 2, 5)]


def _portfolio_rows() -> tuple[list[tuple], list[tuple]]:
    """Results and daily rows for run r2, with one leftover row of run r1.

    Per Rp1 of starting money: (best, middle random run, IHSG, share beaten, verdict).
    """
    since = {"since_2023": "2023-01-01", "since_digest": "2025-09-01"}
    outcomes = {
        ("digest", "since_digest"): (0.96, 0.74, 0.69, 0.93, "no better than random"),
        ("donchian", "since_2023"): (4.05, 1.85, 0.79, 0.995, "helps"),
        ("donchian", "since_digest"): (0.5, 0.97, 0.69, 0.1, "no better than random"),
        ("rsi_weak_market", "since_2023"): (
            0.98,
            1.07,
            0.79,
            0.2,
            "too little history",
        ),
        ("rsi_weak_market", "since_digest"): (
            0.6,
            0.7,
            0.69,
            0.1,
            "too little history",
        ),
    }
    results = [
        ("r1", "digest", "since_digest", "2025-09-01", "2026-11-02", 10, 2, True)
        + (100_000_000, 7.77e8, -0.1, 7e8, 0.5, 1000, 9, 0.5, 0.5, "helps", 7e8, -0.1)
    ]
    daily = [("r1", "digest", "since_digest", 100_000_000, "2025-09-01", 1, 1, 1, 1, 1)]
    for (name, period), (best, middle, ihsg, beaten, verdict) in outcomes.items():
        settings = [(a, 10, 2) for a in AMOUNTS]
        settings += [(100, p, n) for p, n in LIMITS if (p, n) != (10, 2)]
        for amount, positions, new in settings:
            start = amount * 1_000_000
            # Other limits give another result, so a test can tell them apart.
            final = best if (positions, new) == (10, 2) else positions + new / 10
            results.append(
                ("r2", name, period, since[period], "2026-12-04", positions, new)
                + ((amount, positions, new) == (100, 10, 2), start, start * final, -0.4)
                + (start * middle, beaten, 1000 if (positions, new) == (10, 2) else 100)
                + (148, 0.41, 0.84, verdict, start * ihsg, -0.46)
            )
            if (positions, new) == (10, 2):
                for day, part in (("2026-12-03", 1.0), ("2026-12-04", best)):
                    daily.append(
                        ("r2", name, period, start, day, start * part)
                        + (start * 0.5, start * middle, start * 1.1, start * ihsg)
                    )
    return results, daily


@pytest.fixture
def portfolio_db(trial_db) -> Path:
    """trial_db plus the simulation with limited money, for the run on show."""
    results, daily = _portfolio_rows()
    with duckdb.connect(str(trial_db)) as con:
        con.execute(
            """CREATE TABLE backtest.portfolio_results (
            run_id VARCHAR, portfolio VARCHAR, period VARCHAR, start_date DATE,
            end_date DATE, max_positions INTEGER, max_new_per_day INTEGER,
            is_main BOOLEAN, start_balance BIGINT, final_best DOUBLE,
            worst_fall_best DOUBLE, final_random_p50 DOUBLE, beaten_share DOUBLE,
            random_runs INTEGER, trades_taken INTEGER, win_rate DOUBLE,
            skipped_share DOUBLE, verdict VARCHAR, final_ihsg DOUBLE,
            worst_fall_ihsg DOUBLE)"""
        )
        con.execute(
            """CREATE TABLE backtest.portfolio_daily (
            run_id VARCHAR, portfolio VARCHAR, period VARCHAR, start_balance BIGINT,
            date DATE, best DOUBLE, random_p5 DOUBLE, random_p50 DOUBLE,
            random_p95 DOUBLE, ihsg DOUBLE)"""
        )
        for table, rows in (("portfolio_results", results), ("portfolio_daily", daily)):
            marks = ", ".join("?" * len(rows[0]))
            con.executemany(f"INSERT INTO backtest.{table} VALUES ({marks})", rows)
    return trial_db
