import ast
import re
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


def test_dashboard_does_not_import_idx_signal():
    for path in DASHBOARD.rglob("*.py"):
        assert "idx_signal" not in path.read_text(), path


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


def test_stock_stub_reads_ticker(fixture_db, monkeypatch):
    monkeypatch.setenv("IDX_DASHBOARD_DB", str(fixture_db))
    at = AppTest.from_file(str(DASHBOARD / "pages" / "stock.py"))
    at.query_params["ticker"] = "AAAA"
    at.run()
    assert not at.exception
    assert any("AAAA" in m.value for m in at.markdown)
    assert any(common.DISCLAIMER in c.value for c in [*at.caption, *at.markdown])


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
