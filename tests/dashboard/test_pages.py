"""Smoke tests of the four pages with Streamlit's AppTest.

AppTest cannot click links, so each test sets the query parameters directly
and switches to the page the way a link would. The app is always started from
app.py, so st.navigation and st.page_link behave as in the browser.
"""

import shutil
from pathlib import Path
from urllib.parse import parse_qs

import duckdb
import pytest
from streamlit.testing.v1 import AppTest

import common

DASHBOARD = Path(__file__).resolve().parents[2] / "dashboard"
PAGES = ["today", "stock", "live", "strategies"]


def _copy(fixture_db: Path, tmp_path: Path, *statements: str) -> Path:
    path = tmp_path / "pages.duckdb"
    shutil.copy(fixture_db, path)
    con = duckdb.connect(str(path))
    for statement in statements:
        con.execute(statement)
    con.close()
    return path


@pytest.fixture
def full_db(fixture_db, tmp_path) -> Path:
    """The shared fixture plus one sent digest, so Today has a day to show."""
    return _copy(
        fixture_db,
        tmp_path,
        "INSERT INTO signals.digests VALUES"
        " ('2026-12-04', '2026-12-04 19:00:00', 1, false, 'text')",
    )


@pytest.fixture(params=["no rows", "no tables"])
def empty_signals_db(request, fixture_db, tmp_path) -> Path:
    """No live signals: either empty tables, or (a fresh share) no tables at all."""
    if request.param == "no rows":
        return _copy(fixture_db, tmp_path, "DELETE FROM marts.fct_signal")
    return _copy(
        fixture_db,
        tmp_path,
        "DROP TABLE marts.fct_signal",
        "DROP TABLE signals.digests",
    )


def open_page(db: Path, monkeypatch, page: str, **params) -> AppTest:
    """Run the app on `page` with `params` in the URL, like a tapped link."""
    monkeypatch.setenv("IDX_DASHBOARD_DB", str(db))
    at = AppTest.from_file(str(DASHBOARD / "app.py"), default_timeout=30)
    for key, value in params.items():
        at.query_params[key] = value
    at.run()  # AppTest needs one run before it knows the pages
    if page != "today":
        at.switch_page(f"pages/{page}.py").run()
    assert not at.exception, at.exception
    return at


def texts(at: AppTest) -> str:
    """Every piece of visible text on the page, joined, for `in` checks."""
    parts = [
        *(e.value for e in at.title),
        *(e.value for e in at.header),
        *(e.value for e in at.subheader),
        *(e.value for e in at.markdown),
        *(e.value for e in at.caption),
        *(e.value for e in at.info),
        *(e.value for e in at.warning),
        *(e.value for e in at.page_link),
        # Tables as text, so a test can look for a cell's words.
        *(e.value.to_string() for e in at.dataframe),
    ]
    for expander in at.expander:
        parts.append(expander.label)
    return "\n".join(str(p) for p in parts)


@pytest.mark.parametrize("page", PAGES)
def test_page_renders_with_disclaimer(full_db, monkeypatch, page):
    at = open_page(full_db, monkeypatch, page, ticker="AAAA")
    assert common.DISCLAIMER in texts(at)
    assert "Data up to Fri 4 Dec 2026" in texts(at)


@pytest.mark.parametrize("page", PAGES)
def test_page_renders_without_signals(empty_signals_db, monkeypatch, page):
    at = open_page(empty_signals_db, monkeypatch, page, ticker="AAAA")
    assert common.DISCLAIMER in texts(at)


# --- Today -------------------------------------------------------------------


def test_today_rows_link_to_the_stock_page(full_db, monkeypatch):
    at = open_page(full_db, monkeypatch, "today")
    page = texts(at)
    assert "Signals for Fri 4 Dec 2026" in page
    links = [
        (link.proto.page, parse_qs(link.proto.query_string)) for link in at.page_link
    ]
    # One new entry, one exit, one open position (see conftest ROWS).
    assert links == [
        ("stock", {"ticker": ["AAAA"], "strategy": ["ma_cross"]}),
        ("stock", {"ticker": ["BBBB"], "strategy": ["donchian"]}),
        ("stock", {"ticker": ["AAAA"], "strategy": ["donchian"]}),
    ]
    # Each signal carries its out-of-sample record and liquidity label.
    assert "20 trades, 60% wins, mean +2.0%" in page
    assert "thin" in page


def test_today_hides_a_missing_liquidity_label(full_db, monkeypatch):
    con = duckdb.connect(str(full_db))
    con.execute("UPDATE marts.fct_signal SET liquidity_label = NULL")
    con.close()
    at = open_page(full_db, monkeypatch, "today")
    captions = " ".join(c.value for c in at.caption)
    assert "None" not in captions and "<NA>" not in captions and "nan" not in captions
    assert "record: 20 trades" in captions


def test_today_without_digest(empty_signals_db, monkeypatch):
    at = open_page(empty_signals_db, monkeypatch, "today")
    assert "No digest yet" in texts(at)
    assert not at.page_link


# --- Stock -------------------------------------------------------------------


def test_stock_shows_the_ticker(full_db, monkeypatch):
    at = open_page(full_db, monkeypatch, "stock", ticker=" aaaa ")
    page = texts(at)
    assert "AAAA" in at.title[0].value
    assert "Alpha Tbk" in page
    assert not _has_search(at)
    assert "Qualified to signal" in page
    assert "Not qualified: too few trades (<15)" in page
    assert len(at.get("plotly_chart")) == 1


def _has_search(at: AppTest) -> bool:
    return any(box.key == "search" for box in at.selectbox)


def test_stock_strategy_from_the_link(full_db, monkeypatch):
    at = open_page(full_db, monkeypatch, "stock", ticker="AAAA", strategy="donchian")
    [strategy_box] = [box for box in at.selectbox if box.key == "strategy"]
    assert strategy_box.value == "donchian"
    assert strategy_box.options[0] == "All"
    # Only the chosen strategy's verdict is listed (donchian has 8 trades).
    page = texts(at)
    assert "**donchian**: Not qualified: too few trades (<15)" in page
    assert "Qualified to signal" not in page


def test_stock_ignores_an_unknown_strategy(full_db, monkeypatch):
    at = open_page(full_db, monkeypatch, "stock", ticker="AAAA", strategy="nope")
    [strategy_box] = [box for box in at.selectbox if box.key == "strategy"]
    assert strategy_box.value == "All"


def test_stock_flags_special_monitoring_and_delisted(full_db, monkeypatch):
    at = open_page(full_db, monkeypatch, "stock", ticker="BBBB")
    page = texts(at)
    assert "Special monitoring board: never sends signals" in page
    assert "Delisted" in page


@pytest.mark.parametrize("ticker", ["ZZZZ", ""])
def test_stock_unknown_ticker_offers_a_search(full_db, monkeypatch, ticker):
    at = open_page(full_db, monkeypatch, "stock", ticker=ticker)
    assert at.info, "expected a friendly message"
    [search] = [box for box in at.selectbox if box.key == "search"]
    assert search.value is None
    # AppTest lists the options as shown, "TICKER — Name".
    assert "AAAA — Alpha Tbk" in search.options
    assert not any(option.startswith("IHSG") for option in search.options)
    assert common.DISCLAIMER in texts(at)

    search.select("AAAA").run()
    assert not at.exception
    assert at.query_params["ticker"] == "AAAA"
    assert "AAAA" in at.title[0].value


def test_stock_without_backtest_trades(full_db, monkeypatch):
    at = open_page(full_db, monkeypatch, "stock", ticker="A'B")
    page = texts(at)
    assert "No out-of-sample trades" in page
    assert "No live signals for this stock yet." in page


def test_stock_live_signals_carry_their_record(full_db, monkeypatch):
    at = open_page(full_db, monkeypatch, "stock", ticker="AAAA")
    page = texts(at)
    assert "record when signalled: 20 trades, 60% wins, mean +2.0%" in page
    assert "No live signals for this stock yet." not in page


def test_stock_special_monitoring_never_qualifies(fixture_db, tmp_path, monkeypatch):
    # BBBB is on special monitoring; make its numbers qualify anyway.
    db = _copy(
        fixture_db,
        tmp_path,
        "UPDATE marts.fct_strategy_performance"
        " SET may_signal = true, board_history_unknown = true WHERE ticker = 'BBBB'",
    )
    at = open_page(db, monkeypatch, "stock", ticker="BBBB")
    page = texts(at)
    assert "**ma_cross**: Not qualified: special monitoring board" in page
    assert "Qualified to signal" not in page
    assert "Board history unknown" in page


def test_stock_without_a_board(fixture_db, tmp_path, monkeypatch):
    db = _copy(
        fixture_db,
        tmp_path,
        "UPDATE marts.dim_company SET board = NULL WHERE ticker = 'AAAA'",
    )
    at = open_page(db, monkeypatch, "stock", ticker="AAAA")
    # The header line is the company name alone, not "Alpha Tbk · None board".
    assert at.caption[0].value == "Alpha Tbk"


def test_stock_chart_caption_explains_the_markers(full_db, monkeypatch):
    page = texts(open_page(full_db, monkeypatch, "stock", ticker="AAAA"))
    for words in ("entries", "exits", "Green", "red", "grey", "outline", "Live"):
        assert words in page, words


def test_stock_board_history_known_has_no_caption(full_db, monkeypatch):
    at = open_page(full_db, monkeypatch, "stock", ticker="AAAA")
    assert "Board history unknown" not in texts(at)


# --- Live vs backtest --------------------------------------------------------


def test_live_flags_small_samples(full_db, monkeypatch):
    at = open_page(full_db, monkeypatch, "live")
    page = texts(at)
    # ma_cross has 2 closed live trades in the fixture.
    assert "ma_cross: too few trades to judge (n < 10)" in page
    assert len(at.get("plotly_chart")) == 1


def test_live_enough_trades_has_no_note(fixture_db, tmp_path, monkeypatch):
    # Ten closed donchian trades: enough to judge.
    rows = ", ".join(
        "('donchian', 'AAAA', 'p2', '2026-10-01', 'closed', 0.01, 16, 0.5, 0.01)"
        for _ in range(10)
    )
    db = _copy(
        fixture_db,
        tmp_path,
        "INSERT INTO marts.fct_signal (strategy, ticker, params_key, signal_date,"
        " status, net_return, oos_trades, win_rate, mean_net) VALUES " + rows,
    )
    at = open_page(db, monkeypatch, "live")
    page = texts(at)
    assert "donchian: too few trades" not in page
    assert "ma_cross: too few trades to judge (n < 10)" in page


def test_live_caption_says_each_trade_counts_once(full_db, monkeypatch):
    page = texts(open_page(full_db, monkeypatch, "live"))
    assert "weighted" not in page
    assert "each closed live trade counts once" in page


def test_live_without_closed_trades(empty_signals_db, monkeypatch):
    at = open_page(empty_signals_db, monkeypatch, "live")
    assert "No closed live trades yet" in texts(at)
    assert not at.get("plotly_chart")


# --- Strategies --------------------------------------------------------------


def test_strategies_cards_and_survivorship(full_db, monkeypatch):
    at = open_page(full_db, monkeypatch, "strategies")
    page = texts(at)
    assert "ma_cross" in page and "donchian" in page
    assert "4.0 by chance" in page  # mean of the ma_cross repeats 3 and 5
    assert "31 delisted" in page and "82" in page
    assert not any("different runs" in w.value for w in at.warning)


def test_strategies_qualifying_uses_the_pair_rule(full_db, monkeypatch):
    # Chance counts pairs passing the pair rule (phase 4 baseline.py), so the
    # number set against it must count the same thing, not may_signal.
    page = texts(open_page(full_db, monkeypatch, "strategies"))
    assert "Qualifying: **1** vs 4.0 by chance" in page  # ma_cross
    assert "May signal: **1**" in page
    # bollinger: its pair passes the pair rule, but the strategy as a whole is
    # not profitable, so none of its pairs may signal.
    assert "Qualifying: **1** vs n/a by chance" in page
    assert "May signal: **0** (strategy not profitable overall)" in page


def test_strategies_chance_wording(full_db, monkeypatch):
    page = texts(open_page(full_db, monkeypatch, "strategies"))
    assert "placed on random dates (20 repeats)" in page
    assert "shuffled" not in page


def test_strategies_without_results(fixture_db, tmp_path, monkeypatch):
    db = _copy(fixture_db, tmp_path, "DELETE FROM marts.fct_strategy_performance")
    at = open_page(db, monkeypatch, "strategies")
    assert "No backtest results yet." in texts(at)


@pytest.mark.parametrize("table", ["backtest.runs", "backtest.chance_baseline"])
def test_strategies_without_backtest_tables(fixture_db, tmp_path, monkeypatch, table):
    db = _copy(fixture_db, tmp_path, f"DROP TABLE {table}")
    at = open_page(db, monkeypatch, "strategies")
    page = texts(at)
    assert "No backtest results yet." in page
    assert not any("different runs" in w.value for w in at.warning)
    assert common.DISCLAIMER in page


def test_strategies_warns_on_mixed_runs(fixture_db, tmp_path, monkeypatch):
    db = _copy(fixture_db, tmp_path, "DELETE FROM backtest.runs WHERE run_id = 'r2'")
    at = open_page(db, monkeypatch, "strategies")
    assert any("different runs" in w.value for w in at.warning)


# --- shared formatting -------------------------------------------------------


def test_formatting_helpers_handle_missing_values():
    import pandas as pd

    assert common.pct(0.021) == "2.1%"
    assert common.pct(0.021, signed=True) == "+2.1%"
    assert common.pct(None) == common.pct(float("nan")) == common.pct(pd.NA) == "n/a"
    assert common.record_text(20, 0.6, 0.02) == "20 trades, 60% wins, mean +2.0%"
    assert common.record_text(None, None, None) == "no out-of-sample record"
    assert common.is_true(True) and not common.is_true(pd.NA)
