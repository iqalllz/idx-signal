import re
from pathlib import Path

from streamlit.testing.v1 import AppTest

import common
from idx_signal.signals.digest import DISCLAIMER

ROOT = Path(__file__).resolve().parents[2]
DASHBOARD = ROOT / "dashboard"


def test_disclaimer_matches_digest():
    assert common.DISCLAIMER == DISCLAIMER


def test_dashboard_does_not_import_idx_signal():
    for path in DASHBOARD.rglob("*.py"):
        assert "idx_signal" not in path.read_text(), path


def test_dashboard_has_no_write_sql():
    words = re.compile(
        r"\b(CREATE|INSERT|UPDATE|DELETE|DROP|ALTER|COPY)\b", re.IGNORECASE
    )
    for path in DASHBOARD.rglob("*.py"):
        assert not words.search(path.read_text()), path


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
