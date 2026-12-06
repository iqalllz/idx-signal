from datetime import date

import duckdb
import pytest
from dbt_fixtures import build_raw_fixture

from idx_signal import config
from idx_signal.transform import ensure_packages, run_dbt


def test_dbt_debug_connects(tmp_path, monkeypatch):
    monkeypatch.setenv("IDX_DATA_DIR", str(tmp_path))
    build_raw_fixture()
    assert run_dbt(["debug"]) is True


@pytest.fixture(scope="module")
def built_warehouse(tmp_path_factory):
    """Build the fixture data, run `dbt build`, yield a DuckDB connection.

    Module scope: dbt is slow, so every test in a file shares one build.
    tmp_path/monkeypatch are function-scoped, hence MonkeyPatch.context().
    """
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("IDX_DATA_DIR", str(tmp_path_factory.mktemp("data")))
        build_raw_fixture()
        ensure_packages()
        assert run_dbt(["build"])
        # Not read_only: dbt keeps its own connection open in-process, and
        # DuckDB rejects opening the same file with a different configuration.
        con = duckdb.connect(str(config.warehouse_path()))
        yield con
        con.close()


def test_build_succeeds_on_fixture(built_warehouse):
    assert built_warehouse is not None


def test_stg_universe_latest_load_only_and_board_blank_to_null(built_warehouse):
    rows = built_warehouse.execute(
        "SELECT ticker, board FROM staging.stg_universe"
    ).fetchall()
    assert {t for t, _ in rows} == {"AAAA", "BBBB", "CCCC", "DDDD"}
    assert dict(rows)["CCCC"] is None


def test_stg_prices_latest_load_wins(built_warehouse):
    rows = built_warehouse.execute(
        "SELECT close FROM staging.stg_prices WHERE ticker = 'AAAA' AND date = DATE '2026-01-05'"
    ).fetchall()
    assert rows == [(999.0,)]


def test_stg_types(built_warehouse):
    sector_type, delisted_type, delisted_on = built_warehouse.execute(
        "SELECT typeof(sector), typeof(delisted_on), delisted_on "
        "FROM staging.stg_universe WHERE ticker = 'DDDD'"
    ).fetchone()
    assert sector_type == "VARCHAR"
    assert delisted_type == "DATE"
    assert delisted_on == date(2025, 6, 30)


def test_dim_date_calendar(built_warehouse):
    rows = built_warehouse.execute(
        "SELECT date, trading_day_index, prev_trading_date FROM marts.dim_date ORDER BY date"
    ).fetchall()
    assert len(rows) == 8
    dates = [r[0] for r in rows]
    assert date(2026, 1, 9) not in dates  # holiday: IHSG has no row
    assert date(2026, 1, 7) in dates  # IHSG volume is 0 that day, still a trading day
    assert [r[1] for r in rows] == list(range(1, 9))
    assert {r[0]: r[2] for r in rows}[date(2026, 1, 12)] == date(2026, 1, 8)


def test_dim_company_padding_and_missing(built_warehouse):
    rows = built_warehouse.execute(
        "SELECT ticker, last_trade_date, trading_days_with_volume, has_prices, is_delisted "
        "FROM marts.dim_company"
    ).fetchall()
    by_ticker = {r[0]: r[1:] for r in rows}
    assert set(by_ticker) == {"AAAA", "BBBB", "CCCC", "DDDD"}
    assert by_ticker["BBBB"][0] == date(2026, 1, 15)
    assert by_ticker["BBBB"][1] == 6
    assert by_ticker["CCCC"][2] is False
    assert by_ticker["DDDD"][2] is False
    assert by_ticker["DDDD"][3] is True
    assert by_ticker["CCCC"][1] == 0


def test_stg_dates_are_dates(built_warehouse):
    types = built_warehouse.execute(
        "SELECT typeof(p.date), typeof(a.date) "
        "FROM staging.stg_prices p, staging.stg_actions a LIMIT 1"
    ).fetchone()
    assert types == ("DATE", "DATE")
