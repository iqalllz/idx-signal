"""The data file for the React page: same facts as the Streamlit page, as JSON."""

import json
import shutil
import sys
from datetime import date
from pathlib import Path

import duckdb
import pytest

WEB = Path(__file__).resolve().parents[2] / "web"
sys.path.insert(0, str(WEB))

import export_data


@pytest.fixture
def today_db(fixture_db, tmp_path):
    """The shared fixture plus a sent digest for Friday 4 Dec 2026."""
    path = tmp_path / "web.duckdb"
    shutil.copy(fixture_db, path)
    with duckdb.connect(str(path)) as con:
        con.execute(
            "INSERT INTO signals.digests VALUES"
            " ('2026-12-04', '2026-12-04 19:00:00', 1, false, 'text')"
        )
    return path


def build(path, *statements):
    if statements:
        with duckdb.connect(str(path)) as con:
            for statement in statements:
                con.execute(statement)
    with export_data.connect_local(str(path)) as con:
        page = export_data.today(con)
    # What the browser gets: strict JSON, so a NaN would fail here.
    return json.loads(export_data.to_json(page))


def test_the_day_and_the_open_the_rule_buys_at(today_db):
    page = build(today_db)
    assert page["day"] == "2026-12-04"
    # 4 Dec is a Friday: the next open is on Monday, 09:00 in Jakarta.
    assert page["next_open"] == "2026-12-07T09:00:00+07:00"
    assert page["late"] is False
    assert page["index"]["date"] == "2026-12-04"
    assert page["index"]["close"] == 7090


def test_the_next_open_skips_holidays():
    holidays = {date(2026, 12, 24): "x", date(2026, 12, 25): "x"}
    opens = export_data.next_open(date(2026, 12, 23), holidays)
    assert opens.isoformat() == "2026-12-28T09:00:00+07:00"


def test_a_new_signal_carries_its_reason_prices_and_record(today_db):
    (signal,) = build(today_db)["signals"]  # the one from 3 Dec is not new
    assert (signal["ticker"], signal["rule"]) == ("AAAA", "Trend cross")
    assert signal["name"] == "Alpha"
    assert "5-day average price rose above" in signal["why"]
    # 2 Dec had no trade, so it has no close to draw.
    assert [d["date"] for d in signal["days"]] == ["2026-12-01", "2026-12-03"]
    assert signal["days"][-1] == {"date": "2026-12-03", "close": 118, "volume": 1000}
    record = signal["record"]
    assert record["returns"] == [-0.02, 0.10]  # the open trade is not a result
    assert (record["won"], record["typical"]) == (1, pytest.approx(0.04))
    assert record["without_best"] == pytest.approx(-0.02)
    # The digest quoted 20 trades; the backtest now has 2, so the page says so.
    assert signal["quoted"] == {"trades": 20, "average": 0.02}


def test_only_a_volume_rule_has_a_volume_ratio(today_db):
    assert build(today_db)["signals"][0]["volume_ratio"] is None


def test_held_and_due_to_be_sold(today_db):
    page = build(today_db)
    (held,) = page["held"]
    assert (held["ticker"], held["days_left"], held["max_days"]) == ("AAAA", 11, 20)
    assert held["result"] == -0.02
    (due,) = page["to_sell"]
    assert (due["ticker"], due["thin"]) == ("BBBB", True)


def test_finished_trades(today_db):
    page = build(
        today_db,
        "UPDATE marts.fct_signal SET exit_date = '2026-12-02'"
        " WHERE status = 'closed' AND ticker = 'AAAA'",
    )
    assert page["finished"] == [
        {
            "ticker": "AAAA",
            "strategy": "ma_cross",
            "rule": "Trend cross",
            "ended": "2026-12-02",
            "result": 0.10,
            "not_bought": None,
        }
    ]


def test_missing_values_become_null_not_nan(today_db):
    page = build(
        today_db,
        "UPDATE marts.fct_signal SET days_held = NULL, return_to_date = NULL,"
        " last_close = NULL, params_json = NULL, company_name = NULL",
    )
    (held,) = page["held"]
    assert held["days_left"] is None
    assert held["result"] is None
    assert held["name"] == ""


def test_before_the_first_digest_there_is_no_day(fixture_db):
    assert build(fixture_db) == {"day": None}


def test_names_lose_the_company_suffix_even_when_cut_off():
    assert export_data.short_name("Indo Boga Sukses Tbk.") == "Indo Boga Sukses"
    # The source cuts names at 30 characters, sometimes inside the suffix.
    assert export_data.short_name("Alamtri Resources Indonesia Tb") == (
        "Alamtri Resources Indonesia"
    )
    assert export_data.short_name("Tower Bersama Infrastructure T") == (
        "Tower Bersama Infrastructure"
    )


def test_the_log_line_has_counts_only(today_db):
    line = export_data.summary(build(today_db))
    assert line == "2026-12-04: 1 new, 1 to sell, 1 held, 0 finished"
    assert "AAAA" not in line
