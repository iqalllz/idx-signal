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
    """Build the fixture data, run `dbt build`, yield a connection (not read_only: dbt keeps its own
    connection open in-process and DuckDB rejects mixed configurations).

    Module scope: dbt is slow, so every test in a file shares one build.
    tmp_path/monkeypatch are function-scoped, hence MonkeyPatch.context().
    """
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("IDX_DATA_DIR", str(tmp_path_factory.mktemp("data")))
        build_raw_fixture()
        ensure_packages()
        assert run_dbt(["build"])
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
    sector, delisted = built_warehouse.execute(
        "SELECT typeof(sector), typeof(delisted_on) FROM staging.stg_universe LIMIT 1"
    ).fetchone()
    assert sector == "VARCHAR"
    assert delisted == "DATE"
