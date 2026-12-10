import ast
import re
from datetime import date
from pathlib import Path

import duckdb
import streamlit as st
from streamlit.testing.v1 import AppTest

import common
import data
from idx_signal.signals.digest import DISCLAIMER

ROOT = Path(__file__).resolve().parents[2]
DASHBOARD = ROOT / "dashboard"


def test_disclaimer_matches_digest():
    assert common.DISCLAIMER == DISCLAIMER


def imported_modules(source: str) -> set[str]:
    """Top-level names of every module `source` imports."""
    names = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            names |= {alias.name.split(".")[0] for alias in node.names}
        elif isinstance(node, ast.ImportFrom) and node.module:
            names.add(node.module.split(".")[0])
    return names


def test_dashboard_does_not_import_idx_signal():
    # Checked by parsing: the text "idx_signal" may appear (it is also the
    # owner's database name, which data.py refuses to see).
    for path in DASHBOARD.rglob("*.py"):
        assert "idx_signal" not in imported_modules(path.read_text()), path


def test_import_scan_catches_both_forms():
    assert "idx_signal" in imported_modules("import idx_signal.cli")
    assert "idx_signal" in imported_modules("from idx_signal import cli")
    assert "idx_signal" not in imported_modules('x = "idx_signal"')


WRITE_WORDS = re.compile(
    r"\b(CREATE|INSERT|UPDATE|DELETE|DROP|ALTER|COPY)\b", re.IGNORECASE
)


def write_sql_strings(source: str) -> list[str]:
    """String constants in `source` that contain a write keyword.

    Only string literals are checked (SQL lives in strings), so ordinary words
    in comments are fine. Docstrings are skipped: they are prose.
    """
    tree = ast.parse(source)
    docstrings = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Module | ast.FunctionDef | ast.AsyncFunctionDef):
            first = node.body[0] if node.body else None
            if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant):
                docstrings.add(id(first.value))
    return [
        node.value
        for node in ast.walk(tree)
        if isinstance(node, ast.Constant)
        and isinstance(node.value, str)
        and id(node) not in docstrings
        and WRITE_WORDS.search(node.value)
    ]


def test_dashboard_has_no_write_sql():
    for path in DASHBOARD.rglob("*.py"):
        assert not write_sql_strings(path.read_text()), path


def test_write_scan_catches_a_delete_in_a_string():
    assert write_sql_strings('con.execute("DELETE FROM x")')
    assert not write_sql_strings('"""Doc: copy it."""\n# drop this\nx = 1')


def test_requirements_are_pinned():
    lines = [
        line
        for line in (DASHBOARD / "requirements.txt").read_text().splitlines()
        if line and not line.startswith("#")
    ]
    names = {line.split("==")[0].lower() for line in lines}
    assert names >= {"streamlit", "duckdb", "pandas", "plotly"}
    assert all("==" in line for line in lines)


def test_footer_formats_the_data_date():
    from datetime import date

    assert common.format_data_date(date(2026, 12, 7)) == "Mon 7 Dec 2026"


def test_each_run_sees_its_own_database(tmp_path, fixture_db, monkeypatch):
    import duckdb

    other = tmp_path / "other.duckdb"
    con = duckdb.connect(str(other))
    con.execute("CREATE SCHEMA marts")
    con.close()

    def tables_seen(db):
        monkeypatch.setenv("IDX_DASHBOARD_DB", str(db))
        st.cache_resource.clear()
        script = (
            "import data, streamlit as st\n"
            "rows = data.connect().cursor().execute("
            '"SELECT table_name FROM information_schema.tables'
            " WHERE table_catalog = 'idx' AND table_schema = 'marts'\").fetchall()\n"
            "st.markdown(str(sorted(r[0] for r in rows)))"
        )
        at = AppTest.from_string(script).run()
        assert not at.exception
        return at.markdown[0].value

    assert "dim_company" in tables_seen(fixture_db)
    assert "dim_company" not in tables_seen(other)


def test_missing_secrets_show_step_not_details(monkeypatch):
    monkeypatch.delenv("IDX_DASHBOARD_DB", raising=False)
    at = AppTest.from_file(str(DASHBOARD / "pages" / "today.py")).run()
    # The step and the error's class name only: enough to fix the setup,
    # never a secret or the driver's text.
    [message] = [e.value for e in at.error]
    assert message.startswith("Cannot reach the data right now (reading secrets")


def test_bad_share_url_names_the_step(monkeypatch):
    monkeypatch.delenv("IDX_DASHBOARD_DB", raising=False)
    at = AppTest.from_file(str(DASHBOARD / "pages" / "today.py"))
    at.secrets["motherduck_token"] = "not-a-real-token"
    at.secrets["share_url"] = "<SHARE_URL>"
    at.run()
    [message] = [e.value for e in at.error]
    assert "checking share_url failed" in message
    assert "not-a-real-token" not in message


def test_attached_target_names_what_idx_points_to(fixture_db):
    con = duckdb.connect()
    assert data.attached_target(con) is None
    con.execute(f"ATTACH '{fixture_db}' AS idx (READ_ONLY)")
    assert data.attached_target(con) == str(fixture_db)


# --- the account check (only the share, never the owner's database) ----------


def _fake_motherduck(monkeypatch, *statements):
    """Make duckdb.connect("md:") return a local connection prepared by `statements`.

    No network: the cloud code path runs against an in-memory database that
    looks like what MotherDuck would hand back.
    """
    real_connect = duckdb.connect

    def connect(database=":memory:", *args, **kwargs):
        if database != "md:":
            return real_connect(database, *args, **kwargs)
        con = real_connect()
        for statement in statements:
            con.execute(statement)
        return con

    monkeypatch.setattr(duckdb, "connect", connect)


def _cloud_page(monkeypatch) -> AppTest:
    monkeypatch.delenv("IDX_DASHBOARD_DB", raising=False)
    at = AppTest.from_file(str(DASHBOARD / "pages" / "today.py"))
    at.secrets["motherduck_token"] = "not-a-real-token"
    at.secrets["share_url"] = "md:_share/idx_signal_dashboard/abc"
    return at.run()


def test_owner_token_is_refused(monkeypatch):
    # The owner's account sees its own database idx_signal; the dashboard's
    # service account must not, or a leaked app token could write to it.
    _fake_motherduck(monkeypatch, "ATTACH ':memory:' AS idx_signal")
    at = _cloud_page(monkeypatch)
    [message] = [e.value for e in at.error]
    assert "checking the account failed: ValueError" in message
    assert "not-a-real-token" not in message


def test_service_account_passes_the_account_check(tmp_path, monkeypatch):
    # No idx_signal in sight: the check passes and the next step runs (here it
    # fails on purpose, because `idx` is some other database file, so nothing
    # tries to attach the share for real).
    other = tmp_path / "other.duckdb"
    duckdb.connect(str(other)).close()
    _fake_motherduck(monkeypatch, f"ATTACH '{other}' AS idx (READ_ONLY)")
    at = _cloud_page(monkeypatch)
    [message] = [e.value for e in at.error]
    assert "checking the attached share failed" in message


def test_reaches_source_database():
    con = duckdb.connect()
    assert not data.reaches_source_database(con)
    con.execute("ATTACH ':memory:' AS idx_signal")
    assert data.reaches_source_database(con)


# --- query errors after connecting, and the cache key ------------------------


def test_query_error_shows_class_name_only(fixture_db, monkeypatch):
    monkeypatch.setenv("IDX_DASHBOARD_DB", str(fixture_db))
    script = (
        "import duckdb, data, streamlit as st\n"
        "def broken_query(cur):\n"
        "    raise duckdb.CatalogException('details with md:_share/secret')\n"
        "data.run(broken_query)\n"
        "st.markdown('after the query')\n"
    )
    at = AppTest.from_string(script).run()
    assert not at.exception
    [message] = [e.value for e in at.error]
    assert message == "Cannot load this data right now (CatalogException)."
    # st.stop(): nothing after the failed query is drawn.
    assert not at.markdown


def test_new_data_day_refreshes_cached_queries(fixture_db, monkeypatch):
    import queries

    monkeypatch.setenv("IDX_DASHBOARD_DB", str(fixture_db))
    # Each real call of counted_query adds one to a counter kept in the
    # session, so the page shows how many times the query really ran.
    script = (
        "import data, streamlit as st\n"
        "def counted_query(cur):\n"
        "    st.session_state['calls'] = st.session_state.get('calls', 0) + 1\n"
        "    return st.session_state['calls']\n"
        "st.markdown(str(data.run(counted_query)))\n"
    )
    at = AppTest.from_string(script).run()
    assert at.markdown[0].value == "1"
    at.run()
    assert at.markdown[0].value == "1"  # cached

    # The evening job has loaded a new day; once the app notices (the small
    # data-version cache expires), every query runs again.
    monkeypatch.setattr(queries, "data_end", lambda cur: date(2026, 12, 7))
    data._data_version.clear()
    at.run()
    assert at.markdown[0].value == "2"


def test_streamlit_config_hides_error_details():
    import tomllib

    # Streamlit reads .streamlit/config.toml next to the entry point (and in
    # the working directory); see streamlit.config.get_config_files.
    config = tomllib.loads((DASHBOARD / ".streamlit" / "config.toml").read_text())
    assert config["client"]["showErrorDetails"] == "type"


def test_both_config_files_are_the_same():
    # Which of the two Community Cloud reads is not certain; a colour changed in
    # one only would show in the preview and not in the real app.
    import tomllib

    here, root = (
        tomllib.loads((folder / ".streamlit" / "config.toml").read_text())
        for folder in (DASHBOARD, ROOT)
    )
    assert here == root
    assert here["theme"]["light"]["primaryColor"]
    assert here["theme"]["dark"]["primaryColor"]


def test_app_sets_error_details_to_type_in_code():
    # Community Cloud may not read dashboard/.streamlit/config.toml, so the
    # app sets the option itself.
    source = (DASHBOARD / "app.py").read_text()
    assert 'st.set_option("client.showErrorDetails", "type")' in source
