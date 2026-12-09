"""Share creation and the access check (an in-memory DuckDB stands in for
MotherDuck; no network)."""

from datetime import date

import duckdb
import pytest
from typer.testing import CliRunner

from idx_signal import cli, dashboard_access
from idx_signal.dashboard_access import check_access, create_share

runner = CliRunner()
URL = "md:_share/idx_signal_dashboard/0123-abcd"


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


def test_status_text_instead_of_url_falls_back():
    con = FakeCon(create_rows=[("created",)])
    assert create_share(con, "svc_dashboard") == URL


def test_no_url_is_an_error():
    with pytest.raises(RuntimeError):
        create_share(FakeCon(create_rows=[], owned_url=None), "svc_dashboard")


@pytest.mark.parametrize("bad", ["x; DROP", "", "a b", "a'b", "a.b", "a@b", "a-b"])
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
    report = check_access(_attach(db, "(READ_ONLY)"), str(db), attach=False)
    assert report.can_read and report.write_blocked
    assert report.latest_price_date == date(2026, 12, 4)
    assert report.latest_digest_date == date(2026, 12, 3)


def test_check_access_flags_writable(tmp_path):
    db = tmp_path / "share.duckdb"
    _make_db(db)
    con = _attach(db, "")
    report = check_access(con, str(db), attach=False)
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
    report = check_access(_attach(db, "(READ_ONLY)"), str(db), attach=False)
    assert report.can_read and report.latest_digest_date is None


def test_check_access_unreadable(tmp_path):
    db = tmp_path / "empty.duckdb"
    duckdb.connect(str(db)).close()
    report = check_access(_attach(db, "(READ_ONLY)"), str(db), attach=False)
    assert not report.can_read and report.latest_price_date is None
    assert report.error == "reading failed (CatalogException)"


def test_owner_token_is_refused(tmp_path):
    # The owner's account sees its own database idx_signal next to the share;
    # the dashboard's service account must not.
    db = tmp_path / "share.duckdb"
    _make_db(db)
    con = _attach(db, "(READ_ONLY)")
    con.execute("ATTACH ':memory:' AS idx_signal")
    report = check_access(con, str(db), attach=False)
    assert report.can_read  # reading is measured as usual
    assert not report.write_blocked
    assert report.error == "this token can reach idx_signal directly"


class _AttachFails:
    """The account looks like the app's (no idx_signal, no idx); ATTACH fails."""

    def execute(self, sql, params=None):
        if sql.startswith("ATTACH"):
            raise duckdb.Error("Database with name idx already exists / secret text")
        self.last_sql = sql
        return self

    def fetchone(self):
        return (0,) if "count" in self.last_sql else None


def test_attach_failure_is_reported_as_class_name_only():
    # Also covers "alias idx already attached": an error, never a silent skip.
    report = check_access(_AttachFails(), "md:_share/a/b")
    assert not report.can_read
    assert report.error == "attaching failed (Error)"


class _ProbeCon:
    """Reads fine; the write probe fails with a chosen message."""

    def __init__(self, message, drop_fails=False):
        self.message, self.drop_fails = message, drop_fails

    def execute(self, sql, params=None):
        self.last_sql = sql
        if sql.startswith("CREATE TABLE"):
            if self.message is None:
                return self
            raise duckdb.Error(self.message)
        if sql.startswith("DROP") and self.drop_fails:
            raise duckdb.Error("drop failed")
        return self

    def fetchone(self):
        if "duckdb_databases" in self.last_sql:
            return (0,)  # no idx_signal: a service account
        return (date(2026, 12, 4),)

    def close(self):
        pass


def test_probe_failure_other_than_read_only_is_inconclusive():
    report = check_access(_ProbeCon("connection reset"), "x", attach=False)
    assert not report.write_blocked
    assert report.error == "probe inconclusive (Error)"


def test_probe_read_only_message_variants_count_as_blocked():
    for msg in ("attached in read-only mode", "Read Only database", "READONLY"):
        assert check_access(_ProbeCon(msg), "x", attach=False).write_blocked


def test_probe_table_left_behind():
    report = check_access(_ProbeCon(None, drop_fails=True), "x", attach=False)
    assert not report.write_blocked and report.error == "probe table left behind"


def test_cli_check_unexpected_error_class_only(monkeypatch):
    def boom(con, url):
        raise KeyError("SECRET-TOKEN-VALUE")

    monkeypatch.setattr(dashboard_access, "connect_with_token", lambda: FakeCon())
    monkeypatch.setattr(dashboard_access, "check_access", boom)
    result = runner.invoke(cli.app, ["dashboard-check", "--share-url", "md:_share/a/b"])
    assert result.exit_code == 1
    assert "KeyError" in result.output and "SECRET" not in result.output


def _preattached(monkeypatch, db, flag):
    """CLI tests: hand the CLI a connection with the local file as `idx`."""
    real = dashboard_access.check_access
    monkeypatch.setattr(
        dashboard_access, "connect_with_token", lambda: _attach(db, flag)
    )
    monkeypatch.setattr(
        dashboard_access, "check_access", lambda c, u: real(c, u, attach=False)
    )


def test_cli_check_prints_no_token(tmp_path, monkeypatch):
    db = tmp_path / "share.duckdb"
    _make_db(db)
    monkeypatch.setenv("MOTHERDUCK_TOKEN", "SECRET-TOKEN-VALUE")
    _preattached(monkeypatch, db, "(READ_ONLY)")
    result = runner.invoke(cli.app, ["dashboard-check", "--share-url", "md:_share/a/b"])
    assert result.exit_code == 0
    assert "SECRET-TOKEN-VALUE" not in result.output
    assert "2026-12-04" in result.output
    assert "AAAA" not in result.output  # no tickers


def test_cli_check_refuses_the_owner_token(tmp_path, monkeypatch):
    db = tmp_path / "share.duckdb"
    _make_db(db)

    def owner_con():
        con = _attach(db, "(READ_ONLY)")
        con.execute("ATTACH ':memory:' AS idx_signal")
        return con

    real = dashboard_access.check_access
    monkeypatch.setattr(dashboard_access, "connect_with_token", owner_con)
    monkeypatch.setattr(
        dashboard_access, "check_access", lambda c, u: real(c, u, attach=False)
    )
    result = runner.invoke(cli.app, ["dashboard-check", "--share-url", URL])
    assert result.exit_code == 1
    assert "Problem: this token can reach idx_signal directly" in result.output
    assert "Write blocked: no" in result.output


def test_cli_check_names_a_probe_problem_as_such(monkeypatch):
    monkeypatch.setattr(
        dashboard_access, "connect_with_token", lambda: _ProbeCon("reset")
    )
    real = dashboard_access.check_access
    monkeypatch.setattr(
        dashboard_access, "check_access", lambda c, u: real(c, u, attach=False)
    )
    result = runner.invoke(cli.app, ["dashboard-check", "--share-url", URL])
    assert result.exit_code == 1
    assert "Problem: probe inconclusive (Error)" in result.output
    assert "Attach or read failed" not in result.output


def test_cli_check_exit_1_when_writable(tmp_path, monkeypatch):
    db = tmp_path / "share.duckdb"
    _make_db(db)
    _preattached(monkeypatch, db, "")
    result = runner.invoke(cli.app, ["dashboard-check", "--share-url", "md:_share/a/b"])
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


@pytest.mark.parametrize("bad", ["<SHARE_URL>", "relative.duckdb", "md:_share/a'b"])
def test_non_share_url_attaches_nothing(tmp_path, monkeypatch, bad):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("MOTHERDUCK_TOKEN", "x")
    monkeypatch.setattr(
        dashboard_access, "connect_with_token", lambda: duckdb.connect()
    )
    result = runner.invoke(cli.app, ["dashboard-check", "--share-url", bad])
    assert result.exit_code == 1
    assert "not a share URL" in result.output
    assert list(tmp_path.iterdir()) == []  # no stray database file
    with pytest.raises(ValueError):  # and check_access itself refuses too
        check_access(duckdb.connect(), bad)
    assert list(tmp_path.iterdir()) == []


def test_attached_target_reports_existing_idx(tmp_path):
    db = tmp_path / "w.duckdb"
    duckdb.connect(str(db)).close()
    con = duckdb.connect()
    assert dashboard_access.attached_target(con) is None
    con.execute(f"ATTACH '{db}' AS idx (READ_ONLY)")
    assert dashboard_access.attached_target(con) == str(db)


def test_check_access_refuses_idx_pointing_elsewhere(tmp_path):
    db = tmp_path / "other.duckdb"
    duckdb.connect(str(db)).close()
    con = duckdb.connect()
    con.execute(f"ATTACH '{db}' AS idx (READ_ONLY)")
    report = check_access(con, "md:_share/idx_signal_dashboard/abc")
    assert not report.can_read and report.error == "idx is attached to another database"


def test_owner_token_refused_before_attach():
    class OwnerCon:
        def __init__(self):
            self.sql = []

        def execute(self, sql, params=None):
            self.sql.append(sql)
            return self

        def fetchone(self):
            return (1,)  # idx_signal is visible: this is the owner's account

    con = OwnerCon()
    report = check_access(con, "md:_share/idx_signal_dashboard/abc")
    assert report.error == "this token can reach idx_signal directly"
    assert not any(s.startswith("ATTACH") for s in con.sql)
