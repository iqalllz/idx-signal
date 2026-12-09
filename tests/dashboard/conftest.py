"""Test setup for the dashboard.

Streamlit runs `dashboard/app.py` with `dashboard/` as the script directory, so
the modules import each other as top-level names (`import common`). Putting the
same folder on sys.path lets the tests import them exactly the same way.
"""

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
    "marts.dim_company": "ticker VARCHAR, name VARCHAR, sector VARCHAR, board VARCHAR",
    "marts.fct_daily_price": (
        "ticker VARCHAR, date DATE, trading_day_index INTEGER, is_index BOOLEAN,"
        " open DOUBLE, high DOUBLE, low DOUBLE, close DOUBLE, volume BIGINT,"
        " value_traded DOUBLE, adj_close DOUBLE, return_1d DOUBLE"
    ),
    "marts.fct_signal": (
        "strategy VARCHAR, ticker VARCHAR, status VARCHAR, entry_date DATE,"
        " exit_date DATE, entry_price DOUBLE, shares BIGINT, net_return DOUBLE,"
        " holding_days INTEGER, company_name VARCHAR, board VARCHAR,"
        " last_close DOUBLE, return_to_date DOUBLE, days_held INTEGER"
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
        "run_id VARCHAR, run_at TIMESTAMP, data_end DATE, stocks_tested INTEGER"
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


@pytest.fixture(scope="session")
def fixture_db(tmp_path_factory) -> Path:
    """A tiny DuckDB file with the schemas and tables the dashboard reads."""
    path = tmp_path_factory.mktemp("dashboard") / "fixture.duckdb"
    con = duckdb.connect(str(path))
    for schema in ("marts", "backtest", "signals"):
        con.execute(f"CREATE SCHEMA {schema}")
    for table, columns in TABLES.items():
        con.execute(f"CREATE TABLE {table} ({columns})")
    con.execute(
        "INSERT INTO marts.dim_company VALUES ('AAAA', 'Alpha Tbk', 'Tech', 'Utama')"
    )
    con.close()
    return path


@pytest.fixture(autouse=True)
def clear_streamlit_caches():
    """The connection and query caches are per process; tests must not share them."""
    st.cache_resource.clear()
    st.cache_data.clear()
