"""fct_signal on the fixture warehouse: built from a hand-made signals.positions.

The daily build must keep working on a warehouse that has no signals.* tables
(a fresh clone), so the exclusion is tested on its own as well.
"""

import duckdb
import pandas as pd
import pytest
from dbt_fixtures import build_raw_fixture

from idx_signal import config
from idx_signal.signals import store
from idx_signal.signals.replay import POSITION_COLUMNS, POSITION_TYPES
from idx_signal.transform import ensure_packages, run_dbt

DAILY = [
    "build",
    "--exclude",
    "tag:backtest",
    "--exclude",
    "tag:signals",
    "--exclude",
    "tag:trial",
]


def _positions(rows: list[dict]) -> pd.DataFrame:
    frame = pd.DataFrame(rows)
    for col in POSITION_COLUMNS:
        if col not in frame:
            frame[col] = None
    return frame[POSITION_COLUMNS]


def _row(signal_id, ticker, status, **extra):
    base = {
        "signal_id": signal_id,
        "strategy": "ma_cross",
        "ticker": ticker,
        "params_key": "p",
        "snapshot_data_end": pd.Timestamp("2026-01-05").date(),
        "signal_date": pd.Timestamp("2026-01-06").date(),
        "status": status,
    }
    return base | extra


@pytest.fixture
def data_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("IDX_DATA_DIR", str(tmp_path))
    build_raw_fixture()
    ensure_packages()
    return tmp_path


def test_daily_build_passes_without_signals_schema(data_dir):
    assert run_dbt(DAILY, "dev")
    con = duckdb.connect(str(config.warehouse_path()))
    try:
        schemas = {
            r[0] for r in con.sql("select schema_name from duckdb_schemas()").fetchall()
        }
        assert "signals" not in schemas
    finally:
        con.close()


def _write_positions(rows, table="positions"):
    con = duckdb.connect(str(config.warehouse_path()))
    try:
        con.execute("CREATE SCHEMA IF NOT EXISTS signals")
        frame = _positions(rows)  # noqa: F841 - read by DuckDB via the local name
        con.execute(f"CREATE OR REPLACE TABLE signals.{table} AS SELECT * FROM frame")
    finally:
        con.close()


def test_fct_signal_builds_from_positions(data_dir):
    assert run_dbt(DAILY, "dev")
    _write_positions(
        [
            _row(
                "s1",
                "AAAA",
                "closed",
                entry_date=pd.Timestamp("2026-01-06").date(),
                entry_price=101.0,
                shares=500,
                exit_date=pd.Timestamp("2026-01-12").date(),
                net_return=0.05,
                holding_days=3,
            ),
            _row(
                "s2",
                "AAAA",
                "open",
                entry_date=pd.Timestamp("2026-01-12").date(),
                entry_price=104.0,
                shares=200,
            ),
            _row("s3", "BBBB", "signalled"),
        ]
    )
    assert run_dbt(["build", "--select", "tag:signals"], "dev")
    con = duckdb.connect(str(config.warehouse_path()))
    try:
        got = (
            con.sql("select * from marts.fct_signal order by signal_id")
            .df()
            .set_index("signal_id")
        )
    finally:
        con.close()
    assert len(got) == 3
    assert {
        "company_name",
        "board",
        "position_value_idr",
        "last_close",
        "return_to_date",
        "days_held",
    } <= set(got.columns)
    closed, opened, pending = got.loc["s1"], got.loc["s2"], got.loc["s3"]
    assert closed["position_value_idr"] == 500 * 101.0
    assert closed["return_to_date"] == 0.05
    assert closed["days_held"] == 3
    assert opened["last_close"] == 107.0  # AAAA close on 2026-01-15
    # Entered on the 01-12 open (103, dividend factor 0.95), now 107 adjusted.
    assert opened["return_to_date"] == pytest.approx(107.0 / (103.0 * 0.95) - 1)
    assert opened["days_held"] == 3  # 01-13, 01-14, 01-15 after the 01-12 entry
    assert pd.isna(pending["return_to_date"]) and pd.isna(pending["days_held"])
    assert pd.isna(pending["position_value_idr"])
    assert pending["company_name"]


def test_fct_signal_builds_when_positions_is_empty(data_dir):
    assert run_dbt(DAILY, "dev")
    _write_positions([])
    assert run_dbt(["build", "--select", "tag:signals"], "dev")
    con = duckdb.connect(str(config.warehouse_path()))
    try:
        assert con.execute("select count(*) from marts.fct_signal").fetchone()[0] == 0
    finally:
        con.close()


def test_trial_mart_is_the_live_mart_on_other_positions(data_dir):
    assert run_dbt(DAILY, "dev")
    rows = [
        _row("a", "AAAA", "signalled"),
        _row(
            "b",
            "AAAA",
            "open",
            entry_date=pd.Timestamp("2026-01-12").date(),
            entry_price=103.0,
            shares=500,
        ),
    ]
    _write_positions(rows)
    _write_positions(rows, "trial_positions")
    assert run_dbt(["build", "--select", "tag:signals"], "dev")
    assert run_dbt(["build", "--select", "tag:trial"], "dev")
    with duckdb.connect(str(config.warehouse_path())) as con:
        live = con.execute("SELECT * FROM marts.fct_signal ORDER BY 1").df()
        trial = con.execute("SELECT * FROM marts.fct_trial_signal ORDER BY 1").df()
    assert len(trial) == 2 and trial["return_to_date"].notna().sum() == 1
    pd.testing.assert_frame_equal(trial, live)


def test_trial_mart_builds_when_positions_is_empty(data_dir):
    assert run_dbt(DAILY, "dev")
    with duckdb.connect(str(config.warehouse_path())) as con:
        store.write_positions(
            con, pd.DataFrame(columns=POSITION_COLUMNS), POSITION_TYPES, trial=True
        )
    assert run_dbt(["build", "--select", "tag:trial"], "dev")
