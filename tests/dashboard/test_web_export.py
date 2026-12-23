"""The data files of the React site: the Streamlit pages' facts, as JSON."""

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
from export import convert, live, portfolio, source, stocks, strategies, today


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


def change(path, *statements):
    with duckdb.connect(str(path)) as con:
        for statement in statements:
            con.execute(statement)


def as_read(make, path, *args):
    """What the browser gets from `make`: strict JSON, so a NaN would fail here."""
    with source.open_file(str(path)) as con:
        return json.loads(convert.to_json(make(con, *args)))


def build(path, *statements):
    change(path, *statements)
    return as_read(today.page, path)


def stock(path, ticker, on_trial=frozenset()):
    def make(con):
        rows = stocks.queries.companies(con).itertuples()
        company = next(row for row in rows if row.ticker == ticker)
        return stocks.page(con, company, on_trial)

    return as_read(make, path)


# --- Today -----------------------------------------------------------------------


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
    opens = convert.next_open(date(2026, 12, 23), holidays)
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
    assert convert.short_name("Indo Boga Sukses Tbk.") == "Indo Boga Sukses"
    # The source cuts names at 30 characters, sometimes inside the suffix.
    assert convert.short_name("Alamtri Resources Indonesia Tb") == (
        "Alamtri Resources Indonesia"
    )
    assert convert.short_name("Tower Bersama Infrastructure T") == (
        "Tower Bersama Infrastructure"
    )


# --- a stock ---------------------------------------------------------------------


def rule_of(page, strategy):
    return next(rule for rule in page["rules"] if rule["strategy"] == strategy)


def test_a_stock_page_has_its_prices_and_every_rule(fixture_db):
    page = stock(fixture_db, "AAAA")
    assert (page["name"], page["board"]) == ("Alpha", "Utama")
    # The day without a trade has no price, so it is left out.
    assert [day[0] for day in page["days"]] == ["2026-12-01", "2026-12-03"]
    assert page["days"][1] == ["2026-12-03", 105, 120, 100, 118, 1000]
    assert [rule["name"] for rule in page["rules"]] == [
        "Band bounce",
        "Breakout",
        "Oversold bounce",
        "Trend cross",
    ]
    # The newest live signal decides which rule opens first.
    assert page["first_rule"] == "ma_cross"


def test_past_trades_leave_out_the_one_never_sold(fixture_db):
    rule = rule_of(stock(fixture_db, "AAAA"), "ma_cross")
    assert [trade["result"] for trade in rule["trades"]] == [-0.02, 0.10]
    assert rule["record"]["won"] == 1


@pytest.mark.parametrize(
    ("strategy", "status"),
    [
        ("ma_cross", "May send signals"),
        ("donchian", "Sends nothing: too few trades (<15)"),
        ("rsi_reversion", "Sends nothing: mean return not above 0"),
        ("bollinger", "Sends nothing: strategy not profitable overall"),
    ],
)
def test_the_verdict_on_a_rule(fixture_db, strategy, status):
    assert rule_of(stock(fixture_db, "AAAA"), strategy)["status"] == status


def test_a_rule_on_trial_is_never_blamed_on_the_stock(trial_db):
    page = stock(trial_db, "AAAA", {"rsi_weak_market"})
    rule = rule_of(page, "rsi_weak_market")  # only 2 trades, but that is not why
    assert rule["status"] == "Sends nothing: new rule under test"


def test_special_monitoring_never_sends(fixture_db, tmp_path):
    path = tmp_path / "special.duckdb"
    shutil.copy(fixture_db, path)
    change(path, "UPDATE marts.dim_company SET is_special_monitoring = true")
    rule = rule_of(stock(path, "AAAA"), "ma_cross")
    assert rule["sends"] is False
    assert rule["status"] == "Sends nothing: special monitoring board"


def test_the_checks_say_which_ones_decide(fixture_db):
    checks = rule_of(stock(fixture_db, "AAAA"), "ma_cross")["checks"]
    assert [check["decides"] for check in checks] == [True, True, True, False]
    assert [check["passed"] for check in checks] == [True, True, True, False]


def test_live_signals_of_a_stock(today_db):
    rule = rule_of(stock(today_db, "AAAA"), "ma_cross")
    assert [signal["status"] for signal in rule["signals"]] == ["signalled"] * 2 + [
        "closed"
    ]
    closed = rule["signals"][-1]
    assert (closed["result"], closed["sold"]) == (0.10, "2026-11-16")
    assert closed["quoted"] == {"trades": 20, "win_rate": 0.6, "average": 0.02}


def test_a_stock_without_anything_still_has_a_page(fixture_db):
    page = stock(fixture_db, "A'B")
    assert (page["days"], page["rules"], page["first_rule"]) == ([], [], None)
    entry = stocks.list_entry(page)
    assert (entry["close"], entry["live"], entry["rules"]) == (None, None, 0)


def test_the_list_shows_the_most_urgent_state(today_db):
    entry = stocks.list_entry(stock(today_db, "AAAA"))
    # AAAA has a new signal and is held by another rule.
    assert (entry["live"], entry["rules"], entry["close"]) == ("new", 1, 118)
    assert stocks.list_entry(stock(today_db, "BBBB"))["live"] == "sell"


# --- the other pages ----------------------------------------------------------------


def test_strategies(trial_db):
    page = as_read(strategies.page, trial_db)
    assert page["consistent"] is True
    first = page["rules"][0]
    assert (first["name"], first["sends"]) == ("Trend cross", 1)  # sends, so on top
    assert first["luck"] == {"low": 3, "high": 5}
    assert first["verdict"] == "below"
    assert first["gate"] == {
        "passed": False,
        "reason": "good in 2 of 4 years, needs 3",
        "on_trial": False,
    }
    assert [year["year"] for year in first["years"]] == [2025]
    assert first["settings"][-1] == {"year": "live", "key": "p1"}
    assert first["combinations"] == 12
    assert page["coverage"]["stocks"] == 917


def test_strategies_before_the_rule_test_and_before_any_backtest(fixture_db, tmp_path):
    page = as_read(strategies.page, fixture_db)
    assert all(rule["gate"] is None for rule in page["rules"])
    path = tmp_path / "empty.duckdb"
    shutil.copy(fixture_db, path)
    change(path, "DROP TABLE backtest.runs")
    page = as_read(strategies.page, path)
    assert (page["rules"], page["coverage"]) == ([], None)


def test_portfolio(portfolio_db):
    page = as_read(portfolio.page, portfolio_db)
    assert (page["max_stocks"], page["max_per_day"]) == (10, 2)
    digest, *others = page["portfolios"]
    assert digest["name"] == "The digest"
    assert {p["id"]: p["on_trial"] for p in others} == {
        "donchian": False,
        "rsi_weak_market": True,
    }
    (period,) = digest["periods"]
    assert [amount["money"] // 1_000_000 for amount in period["amounts"]] == [
        10,
        25,
        50,
        100,
        250,
    ]
    main = period["amounts"][3]
    assert (main["became"], main["beaten"]) == (96_000_000, 930)
    assert len(period["limits"]) == 9
    assert [limit["main"] for limit in period["limits"]].count(True) == 1
    lines = as_read(portfolio.balances, portfolio_db, "digest", "since_digest", 10**8)
    assert lines["days"] == ["2026-12-03", "2026-12-04"]
    assert lines["best"] == [100, 96]


def test_portfolio_before_the_simulation(fixture_db):
    assert as_read(portfolio.page, fixture_db) == {"portfolios": []}


def test_live(trial_db):
    page = as_read(live.page, trial_db)
    assert page["counts"]["closed"] == len(page["closed"]) == 3
    assert page["due"] == {"waiting": 1, "days": 11}
    assert sorted(page["held"]) == [-0.02, 0.04]
    trial = page["trial"]
    assert trial["since"] == "2026-11-15"
    (weak,) = trial["rules"]
    assert (weak["name"], weak["closed"]) == ("Oversold bounce, weak market", 3)


def test_live_before_the_first_signal(fixture_db, tmp_path):
    path = tmp_path / "none.duckdb"
    shutil.copy(fixture_db, path)
    change(path, "DROP TABLE marts.fct_signal", "DROP TABLE signals.digests")
    page = as_read(live.page, path)
    assert page["counts"]["sent"] == 0
    assert (page["rules"], page["due"]["days"], page["trial"]) == ([], None, None)


# --- the files ----------------------------------------------------------------------


def test_the_script_writes_every_file_and_logs_counts_only(
    portfolio_db, tmp_path, monkeypatch, capsys
):
    monkeypatch.setenv("IDX_DASHBOARD_DB", str(portfolio_db))
    target = tmp_path / "data"
    export_data.main(target)
    # A second run replaces the folder: a stock that is gone leaves no file.
    (target / "stock" / "GONE.json").write_text("{}")
    export_data.main(target)
    names = {str(path.relative_to(target)) for path in target.rglob("*.json")}
    assert names >= {
        "today.json",
        "stocks.json",
        "strategies.json",
        "portfolio.json",
        "live.json",
        "stock/AAAA.json",
        "balance/digest-since_digest-100.json",
    }
    assert "stock/GONE.json" not in names
    assert [path.name for path in tmp_path.glob("data*")] == ["data"]
    line = capsys.readouterr().out
    assert "stocks 3" in line
    assert "AAAA" not in line


def test_the_script_never_replaces_a_folder_it_did_not_make(
    fixture_db, tmp_path, monkeypatch
):
    monkeypatch.setenv("IDX_DASHBOARD_DB", str(fixture_db))
    (tmp_path / "mine.txt").write_text("keep")
    with pytest.raises(SystemExit):
        export_data.main(tmp_path)
    assert (tmp_path / "mine.txt").read_text() == "keep"


def test_the_copy_answers_like_the_original(portfolio_db):
    with source.open_file(str(portfolio_db)) as con:
        copy = source.copy_tables(con)
        for make in (today.page, strategies.page, portfolio.page, live.page):
            assert make(copy) == make(con)
        # Not copied: the text of the digests.
        columns = copy.execute("DESCRIBE idx.signals.digests").fetchall()
    assert [column[0] for column in columns] == ["trading_date", "late"]


def test_the_copy_can_come_from_a_database_with_another_name(portfolio_db):
    # On MotherDuck the owner's database is called idx_signal, not idx.
    with duckdb.connect() as con:
        con.execute(f"ATTACH '{portfolio_db}' AS {source.DATABASE} (READ_ONLY)")
        copy = source.copy_tables(con, source.DATABASE)
    with source.open_file(str(portfolio_db)) as con:
        assert today.page(copy) == today.page(con)


def test_the_cloud_run_reads_the_owners_database(
    portfolio_db, tmp_path, monkeypatch, capsys
):
    def cloud(token):
        assert token == "a-token"
        con = duckdb.connect()
        con.execute(f"ATTACH '{portfolio_db}' AS idx_signal (READ_ONLY)")
        return con

    monkeypatch.delenv("IDX_DASHBOARD_DB", raising=False)
    monkeypatch.setenv("MOTHERDUCK_TOKEN", "a-token")
    monkeypatch.setattr(source, "open_cloud", cloud)
    export_data.main(tmp_path / "data")
    assert "stocks 3" in capsys.readouterr().out
