"""Tests for the MotherDuck loader. Every test uses a local DuckDB file
(IDX_CLOUD_PATH), so nothing touches the network."""

from datetime import date

import duckdb
import pandas as pd
import pytest

from idx_signal import cloud, storage


@pytest.fixture(autouse=True)
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("IDX_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("IDX_CLOUD_PATH", str(tmp_path / "cloud.duckdb"))
    monkeypatch.delenv("MOTHERDUCK_TOKEN", raising=False)
    monkeypatch.delenv("MOTHERDUCK_DATABASE", raising=False)
    return tmp_path


@pytest.fixture
def con():
    connection = cloud.connect()
    yield connection
    connection.close()


def _write(source, day, name="BBCA", rows=1, **cols):
    df = pd.DataFrame(
        {
            "ticker": [name] * rows,
            "date": [pd.Timestamp("2026-12-04")] * rows,
            "close": [9000.0] * rows,
            **{k: [v] * rows for k, v in cols.items()},
        }
    )
    storage.write_raw(df, source, f"load_date={day}", name)


def _count(con, table, where="true"):
    return con.execute(f"SELECT count(*) FROM {table} WHERE {where}").fetchone()[0]


def _types(con, table):
    rows = con.execute(
        "SELECT column_name, data_type FROM information_schema.columns "
        "WHERE table_schema = 'raw' AND table_name = ?",
        [table],
    ).fetchall()
    return dict(rows)


class Proxy:
    """Wraps a connection and raises on SQL starting with `fail_on`."""

    def __init__(self, inner, fail_on):
        self.inner, self.fail_on = inner, fail_on

    def execute(self, sql, *args, **kwargs):
        if sql.lstrip().upper().startswith(self.fail_on):
            raise RuntimeError("boom")
        return self.inner.execute(sql, *args, **kwargs)


def test_database_path_default_and_overrides(monkeypatch):
    monkeypatch.delenv("IDX_CLOUD_PATH")
    assert cloud.database_path() == "md:idx_signal"
    monkeypatch.setenv("MOTHERDUCK_DATABASE", "x")
    assert cloud.database_path() == "md:x"
    monkeypatch.setenv("IDX_CLOUD_PATH", "/tmp/y.duckdb")
    assert cloud.database_path() == "/tmp/y.duckdb"


def test_database_name_must_be_plain_identifier(monkeypatch):
    monkeypatch.delenv("IDX_CLOUD_PATH")
    monkeypatch.setenv("MOTHERDUCK_DATABASE", "x; DROP DATABASE y")
    with pytest.raises(ValueError, match="MOTHERDUCK_DATABASE"):
        cloud.database_path()


def test_connect_md_without_token_raises(monkeypatch):
    monkeypatch.delenv("IDX_CLOUD_PATH")

    def no_network(*args, **kwargs):
        raise AssertionError("must not connect without a token")

    monkeypatch.setattr(duckdb, "connect", no_network)
    with pytest.raises(RuntimeError, match="MOTHERDUCK_TOKEN") as err:
        cloud.connect()
    assert "docs/setup/motherduck.md" in str(err.value)


def test_load_partition_creates_table_with_load_date_and_load_kind(con):
    _write("prices", "2026-12-06")
    assert cloud.load_partition(con, "prices", date(2026, 12, 6)) == 1
    types = _types(con, "prices")
    assert types["load_date"] == "DATE"
    assert types["date"] == "DATE"
    assert con.execute("SELECT load_kind, load_date FROM raw.prices").fetchone() == (
        "full",
        date(2026, 12, 6),
    )


def test_load_kind_null_in_files_becomes_full(con):
    _write("prices", "2026-12-06", load_kind=None)
    cloud.load_partition(con, "prices", date(2026, 12, 6))
    assert con.execute("SELECT load_kind FROM raw.prices").fetchone()[0] == "full"


def test_missing_folder_loads_nothing(con):
    assert cloud.load_partition(con, "prices", date(2026, 12, 6)) == 0


def test_load_day_rerun_replaces_not_duplicates(con):
    _write("prices", "2026-12-05", name="AAA")
    _write("prices", "2026-12-06", name="BBCA", rows=3)
    cloud.load_day(con, date(2026, 12, 5))
    assert cloud.load_day(con, date(2026, 12, 6))["prices"] == 3
    cloud.load_day(con, date(2026, 12, 6))
    assert _count(con, "raw.prices", "load_date = DATE '2026-12-06'") == 3
    # The day gets rewritten with fewer rows: the table must follow the files.
    _write("prices", "2026-12-06", name="BBCA", rows=1)
    cloud.load_day(con, date(2026, 12, 6))
    assert _count(con, "raw.prices", "load_date = DATE '2026-12-06'") == 1
    assert _count(con, "raw.prices", "load_date = DATE '2026-12-05'") == 1


def test_failed_insert_keeps_previous_day(con):
    _write("prices", "2026-12-06", rows=3)
    cloud.load_partition(con, "prices", date(2026, 12, 6))
    _write("prices", "2026-12-06", rows=1)
    with pytest.raises(RuntimeError, match="boom"):
        cloud.load_partition(Proxy(con, "INSERT"), "prices", date(2026, 12, 6))
    assert _count(con, "raw.prices") == 3
    # The connection is usable again (the transaction was rolled back).
    assert cloud.load_partition(con, "prices", date(2026, 12, 6)) == 1
    assert _count(con, "raw.prices") == 1


def test_new_column_added_on_later_load(con):
    _write("prices", "2026-12-05", name="AAA")  # old file: no extra column
    _write("prices", "2026-12-06", name="BBB", volume=100)
    cloud.load_partition(con, "prices", date(2026, 12, 5))
    cloud.load_partition(con, "prices", date(2026, 12, 6))
    rows = dict(con.execute("SELECT ticker, volume FROM raw.prices").fetchall())
    assert rows == {"AAA": None, "BBB": 100}


def test_older_files_missing_column_load_after_newer(con):
    _write("prices", "2026-12-06", name="BBB", volume=100)
    _write("prices", "2026-12-05", name="AAA")
    cloud.load_partition(con, "prices", date(2026, 12, 6))
    cloud.load_partition(con, "prices", date(2026, 12, 5))
    assert _count(con, "raw.prices") == 2


def test_universe_has_no_load_kind_and_dates_are_dates(con):
    df = pd.DataFrame(
        {
            "ticker": ["BBCA"],
            "listing_date": [pd.Timestamp("2000-05-31")],
            "delisted_on": [None],
        }
    )
    storage.write_raw(df, "universe", "load_date=2026-12-06", "idx")
    cloud.load_partition(con, "universe", date(2026, 12, 6))
    types = _types(con, "universe")
    assert "load_kind" not in types
    assert types["listing_date"] == "DATE"
    assert types["delisted_on"] == "DATE"
    assert types["load_date"] == "DATE"


def test_universe_without_date_columns_still_gets_date_types(con):
    storage.write_raw(
        pd.DataFrame({"ticker": ["BBCA"]}), "universe", "load_date=2026-12-06", "idx"
    )
    cloud.load_partition(con, "universe", date(2026, 12, 6))
    assert _types(con, "universe")["delisted_on"] == "DATE"


def test_bootstrap_loads_every_partition(con):
    _write("prices", "2026-12-05", name="AAA")
    _write("prices", "2026-12-06", name="BBB", rows=2)
    _write("actions", "2026-12-06", name="BBB", dividend=1.0)
    first = cloud.bootstrap(con)
    assert first == {"universe": 0, "prices": 3, "actions": 1}
    assert cloud.bootstrap(con) == first
    assert _count(con, "raw.prices") == 3
    assert _count(con, "raw.actions") == 1


def test_first_run_helpers_empty(con):
    assert cloud.recently_active_tickers(con) == set()
    assert cloud.tickers_with_full_load(con) == set()
    assert cloud.latest_ihsg_date(con) is None


def test_helpers_after_load(con):
    _write("prices", "2026-12-06", name="IHSG")
    _write("prices", "2026-12-06", name="BBCA", load_kind="daily")
    cloud.load_day(con, date(2026, 12, 6))
    assert cloud.tickers_with_full_load(con) == {"IHSG"}
    assert cloud.latest_ihsg_date(con) == date(2026, 12, 4)


def test_recently_active_tickers(con):
    con.execute("CREATE SCHEMA marts")
    con.execute(
        "CREATE TABLE marts.dim_date AS SELECT d::DATE AS date FROM "
        "range(DATE '2026-12-01', DATE '2026-12-08', INTERVAL 1 DAY) t(d)"
    )
    con.execute(
        "CREATE TABLE marts.fct_daily_price(ticker VARCHAR, date DATE, has_trade BOOLEAN)"
    )
    con.execute(
        """INSERT INTO marts.fct_daily_price VALUES
        ('BBCA', '2026-12-07', true),
        ('IHSG', '2026-12-07', true),
        ('NOTRADE', '2026-12-07', false),
        ('OLD', '2026-12-01', true)"""
    )
    assert cloud.recently_active_tickers(con) == {"BBCA"}


def test_exists_check_ignores_other_catalog(con, tmp_path):
    other = tmp_path / "other.duckdb"
    seed = duckdb.connect(str(other))
    seed.execute("CREATE SCHEMA raw")
    seed.execute(
        "CREATE TABLE raw.prices AS SELECT 'ZZZZ' AS ticker, NULL AS load_kind"
    )
    seed.close()
    con.execute(f"ATTACH '{other}' AS other")
    assert cloud.tickers_with_full_load(con) == set()
    assert cloud.latest_ihsg_date(con) is None
