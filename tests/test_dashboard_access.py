"""Share creation and the access check (an in-memory DuckDB stands in for
MotherDuck; no network)."""

from datetime import date

import duckdb
import pytest
from typer.testing import CliRunner

from idx_signal import cli, dashboard_access
from idx_signal.dashboard_access import check_access, create_share

runner = CliRunner()
URL = "md:_share/idx_signal/0123-abcd"


class FakeCon:
    """Records SQL; answers CREATE SHARE / owned_shares like MotherDuck."""

    def __init__(self, create_rows=None, owned_url=URL):
        self.sql = []
        self._rows = [(URL,)] if create_rows is None else create_rows
        self._owned = owned_url
        self._last = []

    def execute(self, sql, params=None):
        self.sql.append(sql)
        if sql.startswith("CREATE SHARE"):
            self._last = self._rows
        elif "owned_shares" in sql.lower():
            self._last = [(self._owned,)] if self._owned else []
        else:
            self._last = []
        return self

    def fetchone(self):
        return self._last[0] if self._last else None

    def close(self):
        pass


def test_create_share_sql_and_grant():
    con = FakeCon()
    url = create_share(con, "svc_dashboard")
    assert any(
        "CREATE SHARE IF NOT EXISTS idx_signal_dashboard" in s
        and "ACCESS RESTRICTED" in s
        and "VISIBILITY HIDDEN" in s
        and "UPDATE AUTOMATIC" in s
        for s in con.sql
    )
    assert any(
        "GRANT READ ON SHARE idx_signal_dashboard TO svc_dashboard" in s
        for s in con.sql
    )
    assert url.startswith("md:_share/")


def test_share_url_falls_back_to_owned_shares_when_already_exists():
    con = FakeCon(create_rows=[])
    assert create_share(con, "svc_dashboard") == URL


def test_no_url_is_an_error():
    with pytest.raises(RuntimeError):
        create_share(FakeCon(create_rows=[], owned_url=None), "svc_dashboard")


@pytest.mark.parametrize("bad", ["x; DROP", "", "a b", "a'b"])
def test_grantee_is_validated(bad):
    con = FakeCon()
    with pytest.raises(ValueError):
        create_share(con, bad)
    assert con.sql == []  # nothing ran


def _make_db(path):
    con = duckdb.connect(str(path))
    con.execute("CREATE SCHEMA marts; CREATE SCHEMA signals")
    con.execute("CREATE TABLE marts.fct_daily_price(date DATE, ticker VARCHAR)")
    con.execute(
        "INSERT INTO marts.fct_daily_price VALUES ('2026-12-03','AAAA'), ('2026-12-04','AAAA')"
    )
    con.execute("CREATE TABLE signals.digests(trading_date DATE)")
    con.execute("INSERT INTO signals.digests VALUES ('2026-12-03')")
    con.close()


def _attach(path, flag):
    con = duckdb.connect()
    con.execute(f"ATTACH '{path}' AS idx {flag}")
    return con


def test_check_access_reports_blocked_write(tmp_path):
    db = tmp_path / "share.duckdb"
    _make_db(db)
    report = check_access(_attach(db, "(READ_ONLY)"), str(db))
    assert report.can_read and report.write_blocked
    assert report.latest_price_date == date(2026, 12, 4)
    assert report.latest_digest_date == date(2026, 12, 3)


def test_check_access_flags_writable(tmp_path):
    db = tmp_path / "share.duckdb"
    _make_db(db)
    con = _attach(db, "")
    report = check_access(con, str(db))
    assert report.can_read and not report.write_blocked
    # the probe table is removed again
    names = [
        r[0] for r in con.execute("SELECT table_name FROM duckdb_tables()").fetchall()
    ]
    assert "__probe" not in names


def test_check_access_without_digests_table(tmp_path):
    db = tmp_path / "share.duckdb"
    con = duckdb.connect(str(db))
    con.execute("CREATE SCHEMA marts")
    con.execute("CREATE TABLE marts.fct_daily_price(date DATE)")
    con.execute("INSERT INTO marts.fct_daily_price VALUES ('2026-12-04')")
    con.close()
    report = check_access(_attach(db, "(READ_ONLY)"), str(db))
    assert report.can_read and report.latest_digest_date is None


def test_check_access_unreadable(tmp_path):
    db = tmp_path / "empty.duckdb"
    duckdb.connect(str(db)).close()
    report = check_access(_attach(db, "(READ_ONLY)"), str(db))
    assert not report.can_read and report.latest_price_date is None


def test_check_access_attach_failure_is_reported(tmp_path):
    report = check_access(duckdb.connect(), str(tmp_path / "missing.duckdb"))
    assert not report.can_read
    assert report.error  # a class name, not the driver text


def test_cli_check_prints_no_token(tmp_path, monkeypatch):
    db = tmp_path / "share.duckdb"
    _make_db(db)
    monkeypatch.setenv("MOTHERDUCK_TOKEN", "SECRET-TOKEN-VALUE")
    monkeypatch.setattr(
        dashboard_access, "connect_with_token", lambda: _attach(db, "(READ_ONLY)")
    )
    result = runner.invoke(cli.app, ["dashboard-check", "--share-url", str(db)])
    assert result.exit_code == 0
    assert "SECRET-TOKEN-VALUE" not in result.output
    assert "2026-12-04" in result.output
    assert "AAAA" not in result.output  # no tickers


def test_cli_check_exit_1_when_writable(tmp_path, monkeypatch):
    db = tmp_path / "share.duckdb"
    _make_db(db)
    monkeypatch.setattr(dashboard_access, "connect_with_token", lambda: _attach(db, ""))
    result = runner.invoke(cli.app, ["dashboard-check", "--share-url", str(db)])
    assert result.exit_code == 1
    assert "Write blocked: no" in result.output


def test_cli_check_without_token(monkeypatch):
    monkeypatch.delenv("MOTHERDUCK_TOKEN", raising=False)
    result = runner.invoke(cli.app, ["dashboard-check", "--share-url", "md:_share/a/b"])
    assert result.exit_code == 1
    assert "MOTHERDUCK_TOKEN" in result.output


def test_cli_share_prints_only_the_url(monkeypatch):
    monkeypatch.setenv("MOTHERDUCK_TOKEN", "SECRET-TOKEN-VALUE")
    monkeypatch.setattr(dashboard_access, "connect_with_token", lambda: FakeCon())
    result = runner.invoke(cli.app, ["dashboard-share", "--grantee", "svc_dashboard"])
    assert result.exit_code == 0
    assert result.output.strip() == URL


def test_cli_share_bad_grantee(monkeypatch):
    monkeypatch.setenv("MOTHERDUCK_TOKEN", "x")
    monkeypatch.setattr(dashboard_access, "connect_with_token", lambda: FakeCon())
    result = runner.invoke(cli.app, ["dashboard-share", "--grantee", "a; DROP"])
    assert result.exit_code == 1


def test_cli_share_driver_error_shows_class_only(monkeypatch):
    class Boom(FakeCon):
        def execute(self, sql, params=None):
            raise duckdb.Error("token abc leaked in text")

    monkeypatch.setenv("MOTHERDUCK_TOKEN", "x")
    monkeypatch.setattr(dashboard_access, "connect_with_token", lambda: Boom())
    result = runner.invoke(cli.app, ["dashboard-share", "--grantee", "svc_dashboard"])
    assert result.exit_code == 1
    assert "leaked" not in result.output
    assert "Error" in result.output
