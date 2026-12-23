"""Smoke tests of the pages with Streamlit's AppTest.

AppTest cannot click links, so each test sets the query parameters directly
and switches to the page the way a link would. The app is always started from
app.py, so st.navigation and st.page_link behave as in the browser.
"""

import re
import shutil
from pathlib import Path
from urllib.parse import parse_qs

import duckdb
import pytest
from streamlit.testing.v1 import AppTest

import common

DASHBOARD = Path(__file__).resolve().parents[2] / "dashboard"
PAGES = ["today", "stock", "live", "strategies", "portfolio"]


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
        *(e.proto.label for e in at.page_link),
        *(f"{e.label} {e.value}" for e in at.metric),
        # Tables as text, so a test can look for a cell's words.
        *(e.value.to_string() for e in at.dataframe),
    ]
    for expander in at.expander:
        parts.append(expander.label)
    text = "\n".join(str(p) for p in parts)
    # ":red[-5.0%]" and ":orange-badge[Thin]" are colour only: keep the words.
    return re.sub(r":[a-z]+(?:-badge)?\[([^\]]*)\]", r"\1", text)


def drawings_on(at: AppTest) -> list[str]:
    """The text a screen reader gets for each drawing (st.html) on the page."""
    found = []
    for element in at.get("html"):
        found += re.findall(r'aria-label="([^"]*)"', element.proto.body)
    return found


def stock_links(at: AppTest) -> list[tuple]:
    """(ticker, strategy) of every link to a stock; the page menu has none."""
    links = [parse_qs(e.proto.query_string) for e in at.page_link]
    return [(q["ticker"][0], q["strategy"][0]) for q in links if "ticker" in q]


@pytest.mark.parametrize("page", PAGES)
def test_page_renders_with_disclaimer(full_db, monkeypatch, page):
    at = open_page(full_db, monkeypatch, page, ticker="AAAA")
    assert common.DISCLAIMER in texts(at)
    assert "Data up to Fri 4 Dec 2026" in texts(at)


@pytest.mark.parametrize("page", PAGES)
def test_page_renders_without_signals(empty_signals_db, monkeypatch, page):
    at = open_page(empty_signals_db, monkeypatch, page, ticker="AAAA")
    assert common.DISCLAIMER in texts(at)


@pytest.mark.parametrize("page", PAGES)
def test_page_renders_before_the_first_backtest(full_db, monkeypatch, page):
    con = duckdb.connect(str(full_db))
    for table in ("runs", "fold_params", "chance_baseline"):
        con.execute(f"DROP TABLE backtest.{table}")
    con.execute("DELETE FROM marts.fct_backtest_trade")
    con.execute("DELETE FROM marts.fct_strategy_performance")
    con.close()
    at = open_page(full_db, monkeypatch, page, ticker="AAAA")
    assert common.DISCLAIMER in texts(at)


# --- the menu and the addresses ----------------------------------------------


def test_the_menu_shows_every_page(full_db, monkeypatch):
    # Only checked on Today: after switch_page, AppTest runs the page's script
    # alone, without app.py (which draws the menu before every page).
    at = open_page(full_db, monkeypatch, "today")
    labels = [e.proto.label for e in at.page_link if not e.proto.query_string]
    assert labels == ["Today", "Stock", "Live", "Strategies", "Portfolio"]


def test_every_address_exists(full_db, monkeypatch):
    # Streamlit ignores the url_path of the default page, so /today needs a page
    # of its own: without it, the address opens with "Page not found".
    import streamlit as st

    seen = []
    real = st.navigation

    def recording(pages, **options):
        seen.extend(pages)
        return real(pages, **options)

    monkeypatch.setattr(st, "navigation", recording)
    open_page(full_db, monkeypatch, "today")
    assert [p.url_path for p in seen] == ["", *PAGES]


# --- Today -------------------------------------------------------------------


def test_today_links_every_signal_to_its_stock_page(full_db, monkeypatch):
    at = open_page(full_db, monkeypatch, "today")
    assert at.title[0].value == "Friday 4 December"
    # One new entry, one exit, one held position, then the trade that closed
    # within two weeks (none here; see conftest ROWS).
    assert stock_links(at) == [
        ("AAAA", "ma_cross"),
        ("BBBB", "donchian"),
        ("AAAA", "donchian"),
    ]


def test_today_counts(full_db, monkeypatch):
    at = open_page(full_db, monkeypatch, "today")
    assert [(m.label, m.value) for m in at.metric] == [
        ("New", "1"),
        ("To sell", "1"),
        ("Held", "1"),
    ]


def test_today_card_explains_the_signal_and_shows_every_past_trade(
    full_db, monkeypatch
):
    at = open_page(full_db, monkeypatch, "today")
    page = texts(at)
    assert "Alpha Tbk" in page
    assert "The 5-day average price rose above the 20-day average." in page
    # AAAA ma_cross has two closed past trades: +10% and -2%.
    assert "2 trades: 1 won, 1 did not. Typical +4.0%." in drawings_on(at)
    assert "2 past trades, **1 won**. Typical **+4.0%**, average +4.0%" in page
    # The digest quoted another backtest run; say so instead of hiding it.
    assert "The digest quoted 20 trades, 60% wins, mean +2.0%" in page


def test_today_warns_when_one_trade_carries_the_record(full_db, monkeypatch):
    con = duckdb.connect(str(full_db))
    con.execute(
        "UPDATE marts.fct_backtest_trade SET net_return = -0.02"
        " WHERE ticker = 'AAAA' AND strategy = 'donchian'"
    )
    con.execute(
        "INSERT INTO marts.fct_backtest_trade (strategy, ticker, entry_date,"
        " entry_price, exit_date, exit_price, exit_reason, net_return) VALUES"
        " ('ma_cross', 'AAAA', '2025-05-05', 100, '2025-05-12', 95, 'signal', -0.05)"
    )
    con.close()
    # ma_cross: +10%, -2%, -5% averages +1%, but -3.5% without the +10%.
    page = texts(open_page(full_db, monkeypatch, "today"))
    assert "Without its best trade the average is -3.5%" in page


def test_today_signal_without_past_trades_still_shows_the_quoted_record(
    full_db, monkeypatch
):
    con = duckdb.connect(str(full_db))
    con.execute("DELETE FROM marts.fct_backtest_trade")
    con.close()
    at = open_page(full_db, monkeypatch, "today")
    assert "20 trades, 60% wins, mean +2.0%" in texts(at)
    assert not drawings_on(at)


def test_today_marks_thinly_traded_stocks(full_db, monkeypatch):
    con = duckdb.connect(str(full_db))
    con.execute(
        "UPDATE marts.fct_signal SET liquidity_label = 'thin'"
        " WHERE status = 'signalled'"
    )
    con.close()
    assert "Thinly traded" in texts(open_page(full_db, monkeypatch, "today"))


def test_today_missing_values_never_print_as_none(full_db, monkeypatch):
    con = duckdb.connect(str(full_db))
    con.execute(
        "UPDATE marts.fct_signal SET liquidity_label = NULL, company_name = NULL,"
        " params_json = NULL, last_close = NULL, days_held = NULL,"
        " return_to_date = NULL, oos_trades = NULL, win_rate = NULL, mean_net = NULL"
    )
    con.close()
    page = texts(open_page(full_db, monkeypatch, "today"))
    assert not re.search(r"\b(None|nan|NaN)\b|<NA>", page), page


def test_today_held_position_says_how_long_is_left(full_db, monkeypatch):
    page = texts(open_page(full_db, monkeypatch, "today"))
    # 9 trading days after the entry day: the 10th day of at most 20.
    assert "day 10 of 20" in page and "-2.0%" in page


def test_today_long_lists_of_held_positions_are_folded(full_db, monkeypatch):
    con = duckdb.connect(str(full_db))
    con.execute(
        "INSERT INTO marts.fct_signal (strategy, ticker, signal_date, status,"
        " params_json, days_held, return_to_date) SELECT 'donchian',"
        " 'T' || lpad(CAST(i AS VARCHAR), 3, '0'), '2026-12-01', 'open',"
        ' \'{"n": 20, "m": 5}\', 2, 0.01 FROM range(30) t(i)'
    )
    con.close()
    at = open_page(full_db, monkeypatch, "today")
    assert [e.label for e in at.expander] == ["Show the other 23"]
    # AAAA (day 10) is sold first, so it comes before the younger ones.
    assert stock_links(at)[2] == ("AAAA", "donchian")


def test_today_shows_trades_that_just_ended(full_db, monkeypatch):
    con = duckdb.connect(str(full_db))
    con.execute(
        "INSERT INTO marts.fct_signal (strategy, ticker, signal_date, status,"
        " not_filled_reason, exit_date, exit_reason, net_return) VALUES"
        " ('donchian', 'BBBB', '2026-11-05', 'closed', NULL, '2026-12-03',"
        "  'time_stop', 0.07),"
        " ('ma_cross', 'BBBB', '2026-12-02', 'not_filled', 'ara_no_fill', NULL,"
        "  NULL, NULL)"
    )
    con.close()
    page = texts(open_page(full_db, monkeypatch, "today"))
    assert "Finished in the last two weeks" in page
    assert "+7.0%" in page and "limit up, no fill" in page


def test_link_labels_fit_on_a_phone(full_db, monkeypatch):
    # Streamlit cuts a link's label off at the edge; about 44 characters fit.
    con = duckdb.connect(str(full_db))
    con.execute(
        "INSERT INTO marts.fct_signal (strategy, ticker, signal_date, status,"
        " exit_date, net_return, not_filled_reason) SELECT 'rsi_reversion', 'BBBB',"
        " '2026-11-05', 'closed', '2026-11-30', -0.123, NULL FROM range(12)"
    )
    con.execute(
        "INSERT INTO marts.fct_signal (strategy, ticker, signal_date, status,"
        " not_filled_reason) VALUES ('rsi_reversion', 'BBBB', '2026-11-30',"
        " 'not_filled', 'zero_lots')"
    )
    con.close()
    for page in ("today", "live"):
        at = open_page(full_db, monkeypatch, page)
        labels = [
            re.sub(r":[a-z]+\[([^\]]*)\]|\*\*", r"\1", e.proto.label)
            for e in at.page_link
        ]
        assert max(map(len, labels)) <= 44, max(labels, key=len)
        if page == "today":
            assert "Show the other 5" in [e.label for e in at.expander]


def test_today_index_line(full_db, monkeypatch):
    page = texts(open_page(full_db, monkeypatch, "today"))
    assert "IHSG 7,090, +0.7%" in page


def test_today_says_when_the_index_is_not_in_yet(full_db, monkeypatch):
    con = duckdb.connect(str(full_db))
    con.execute(
        "UPDATE marts.fct_daily_price SET close_traded = NULL"
        " WHERE ticker = 'IHSG' AND date = '2026-12-04'"
    )
    con.close()
    page = texts(open_page(full_db, monkeypatch, "today"))
    assert (
        "IHSG for this day is not in yet. On Tue 1 Dec 2026 it closed at 7,040" in page
    )


def test_today_says_when_a_digest_was_late_or_a_newer_day_waits(full_db, monkeypatch):
    con = duckdb.connect(str(full_db))
    con.execute("UPDATE signals.digests SET late = true")
    con.execute(
        "INSERT INTO marts.fct_daily_price (ticker, date, is_index, close_traded)"
        " VALUES ('IHSG', '2026-12-07', true, 7100)"
    )
    con.close()
    page = texts(open_page(full_db, monkeypatch, "today"))
    assert "This digest went out late" in page
    assert "Prices for Mon 7 Dec 2026 are in, but its digest is not" in page


def test_today_without_digest(empty_signals_db, monkeypatch):
    at = open_page(empty_signals_db, monkeypatch, "today")
    assert "No digest yet" in texts(at)
    assert not stock_links(at)


# --- Stock -------------------------------------------------------------------


def search_box(at: AppTest):
    [box] = [b for b in at.selectbox if b.label == "Search a stock"]
    return box


def rule_box(at: AppTest):
    [box] = [b for b in at.selectbox if b.label == "Rule"]
    return box


def test_stock_shows_the_ticker(full_db, monkeypatch):
    at = open_page(full_db, monkeypatch, "stock", ticker=" aaaa ", strategy="ma_cross")
    page = texts(at)
    assert at.title[0].value == "AAAA"
    assert "Alpha Tbk" in page
    assert "Rp118" in page  # the last traded close (3 Dec)
    assert "Last traded on Thu 3 Dec 2026" in page
    assert "Qualified to signal" in page
    assert len(at.get("plotly_chart")) == 1


def test_stock_can_always_be_changed(full_db, monkeypatch):
    at = open_page(full_db, monkeypatch, "stock", ticker="AAAA", strategy="donchian")
    search_box(at).select("BBBB").run()
    assert not at.exception
    assert at.title[0].value == "BBBB"
    assert at.query_params["ticker"] == "BBBB"


def test_stock_rule_from_the_link(full_db, monkeypatch):
    at = open_page(full_db, monkeypatch, "stock", ticker="AAAA", strategy="donchian")
    assert rule_box(at).value == "donchian"
    assert "Breakout" in rule_box(at).options
    page = texts(at)
    # Bold is the chosen rule's verdict; the other rules' are in the list below.
    assert "**Not qualified: too few trades (<15)**" in page
    assert "**Qualified to signal**" not in page


@pytest.mark.parametrize("params", [{}, {"strategy": "nope"}])
def test_stock_without_a_known_rule_picks_the_newest_signal(
    full_db, monkeypatch, params
):
    at = open_page(full_db, monkeypatch, "stock", ticker="AAAA", **params)
    assert rule_box(at).value == "ma_cross"  # signalled on 4 Dec


def test_stock_changing_the_rule_changes_the_address(full_db, monkeypatch):
    at = open_page(full_db, monkeypatch, "stock", ticker="AAAA", strategy="donchian")
    rule_box(at).select("ma_cross").run()
    assert not at.exception
    assert at.query_params["strategy"] == "ma_cross"
    assert "Qualified to signal" in texts(at)


def test_stock_explains_a_new_signal(full_db, monkeypatch):
    at = open_page(full_db, monkeypatch, "stock", ticker="AAAA", strategy="ma_cross")
    page = texts(at)
    assert "New signal, Fri 4 Dec 2026" in page
    assert "The 5-day average price rose above the 20-day average." in page
    assert "At the next open" in page
    assert "Sell: Sell" not in page.replace("*", "")
    assert "Sell when the 5-day MA crosses below the 20-day MA" in page


def test_stock_explains_a_held_position(full_db, monkeypatch):
    at = open_page(full_db, monkeypatch, "stock", ticker="AAAA", strategy="donchian")
    page = texts(at)
    assert "Held, day 10 of 20" in page
    assert "-2.0% so far, before fees" in page


def test_stock_explains_a_position_to_be_sold(full_db, monkeypatch):
    at = open_page(full_db, monkeypatch, "stock", ticker="BBBB", strategy="donchian")
    assert "To be sold" in texts(at)


def test_stock_explains_a_closed_trade(full_db, monkeypatch):
    at = open_page(full_db, monkeypatch, "stock", ticker="BBBB", strategy="ma_cross")
    page = texts(at)
    assert "Closed on Fri 16 Oct 2026" in page and "-5.0% after fees" in page


def test_stock_volume_rule_says_there_is_no_stop_loss(full_db, monkeypatch):
    con = duckdb.connect(str(full_db))
    con.execute(
        "INSERT INTO marts.fct_signal (strategy, ticker, signal_date, status,"
        " params_json) VALUES ('volume_spike', 'AAAA', '2026-12-04', 'signalled',"
        ' \'{"x": 2, "h": 20}\')'
    )
    con.close()
    at = open_page(
        full_db, monkeypatch, "stock", ticker="AAAA", strategy="volume_spike"
    )
    page = texts(at)
    assert "Sell after 20 trading days." in page
    assert "no stop-loss" in page


def test_stock_record_and_checks(full_db, monkeypatch):
    con = duckdb.connect(str(full_db))
    con.execute(
        "UPDATE marts.fct_strategy_performance SET total_compounded = 0.08,"
        " buy_and_hold_return = 0.50 WHERE ticker = 'AAAA' AND strategy = 'ma_cross'"
    )
    con.close()
    at = open_page(full_db, monkeypatch, "stock", ticker="AAAA", strategy="ma_cross")
    assert [(m.label, m.value) for m in at.metric] == [
        ("Won", "1 of 2"),
        ("Typical", "+4.0%"),
        ("Average", "+4.0%"),
        ("Worst", "-2.0%"),
    ]
    assert "2 trades: 1 won, 1 did not. Typical +4.0%." in drawings_on(at)
    page = texts(at)
    assert "**Yes.** Enough trades to judge: 20, at least 15 needed" in page
    assert "**No.** Still positive without its best trade: -2.0%" in page
    assert "**No.** Made more than holding the stock: +8.0% against +50.0%" in page


def test_stock_lists_the_other_rules(full_db, monkeypatch):
    at = open_page(full_db, monkeypatch, "stock", ticker="AAAA", strategy="ma_cross")
    page = texts(at)
    assert "**Breakout:** 8 trades, average +5.0%" in page
    assert "Not qualified: mean return not above 0" in page
    # No links: Streamlit does not change the address for a link to the page it
    # is on, so a copied address would open the wrong rule. The Rule box does.
    assert stock_links(at) == []
    assert "Pick one in the Rule box above" in page


def test_stock_flags_special_monitoring_and_delisted(full_db, monkeypatch):
    page = texts(open_page(full_db, monkeypatch, "stock", ticker="BBBB"))
    assert "Special monitoring board: never sends signals" in page
    assert "Delisted" in page


@pytest.mark.parametrize("ticker", ["ZZZZ", ""])
def test_stock_unknown_ticker_offers_a_search(full_db, monkeypatch, ticker):
    at = open_page(full_db, monkeypatch, "stock", ticker=ticker)
    assert at.info, "expected a friendly message"
    search = search_box(at)
    assert search.value is None
    assert "AAAA, Alpha Tbk" in search.options
    assert not any(option.startswith("IHSG") for option in search.options)
    assert common.DISCLAIMER in texts(at)

    search.select("AAAA").run()
    assert not at.exception
    assert at.query_params["ticker"] == "AAAA"
    assert "AAAA" in at.title[0].value


def test_stock_never_tested(full_db, monkeypatch):
    page = texts(open_page(full_db, monkeypatch, "stock", ticker="A'B"))
    assert "No rule has been tested on this stock" in page
    assert "No prices for this stock" in page


def test_stock_live_signals_carry_their_record(full_db, monkeypatch):
    at = open_page(full_db, monkeypatch, "stock", ticker="AAAA", strategy="ma_cross")
    page = texts(at)
    assert "record when signalled: 20 trades, 60% wins, mean +2.0%" in page


def test_stock_hides_signals_that_were_never_sent(full_db, monkeypatch):
    con = duckdb.connect(str(full_db))
    con.execute(
        "INSERT INTO marts.fct_signal (strategy, ticker, signal_date, status,"
        " not_filled_reason) VALUES ('rsi_reversion', 'AAAA', '2026-12-04',"
        " 'not_filled', 'liquidity_estimate')"
    )
    con.close()
    at = open_page(
        full_db, monkeypatch, "stock", ticker="AAAA", strategy="rsi_reversion"
    )
    assert "No live signal from this rule on this stock yet." in texts(at)


def test_stock_special_monitoring_never_qualifies(fixture_db, tmp_path, monkeypatch):
    # BBBB is on special monitoring; make its numbers qualify anyway.
    db = _copy(
        fixture_db,
        tmp_path,
        "UPDATE marts.fct_strategy_performance"
        " SET may_signal = true, board_history_unknown = true WHERE ticker = 'BBBB'",
    )
    at = open_page(db, monkeypatch, "stock", ticker="BBBB", strategy="ma_cross")
    page = texts(at)
    assert "Not qualified: special monitoring board" in page
    assert "Qualified to signal" not in page
    assert "Board history unknown" in page


def test_stock_without_a_board(fixture_db, tmp_path, monkeypatch):
    db = _copy(
        fixture_db,
        tmp_path,
        "UPDATE marts.dim_company SET board = NULL WHERE ticker = 'AAAA'",
    )
    page = texts(open_page(db, monkeypatch, "stock", ticker="AAAA"))
    assert "Alpha Tbk" in page and "None" not in page


def test_stock_chart_leaves_out_a_trade_the_backtest_never_closed(full_db, monkeypatch):
    # The backtest values a trade that is still open on its last day, and gives it
    # that day as exit_date. It was not sold, so it is not a won or lost trade.
    con = duckdb.connect(str(full_db))
    con.execute("DELETE FROM marts.fct_backtest_trade")
    con.execute(
        "INSERT INTO marts.fct_backtest_trade (strategy, ticker, entry_date,"
        " entry_price, exit_date, exit_price, exit_reason, net_return) VALUES"
        " ('ma_cross', 'AAAA', '2026-12-01', 100, '2026-12-03', 118,"
        "  'open_at_end', 0.18)"
    )
    con.close()
    at = open_page(full_db, monkeypatch, "stock", ticker="AAAA", strategy="ma_cross")
    [chart] = at.get("plotly_chart")
    assert "Past trade" not in chart.proto.spec


def test_stock_chart_range(full_db, monkeypatch):
    at = open_page(full_db, monkeypatch, "stock", ticker="AAAA")
    [ranges] = [b for b in at.segmented_control if b.label == "Range"]
    assert ranges.options == ["3M", "6M", "1Y", "All"]
    assert ranges.value == "3M"
    ranges.set_value("All").run()
    assert not at.exception
    assert len(at.get("plotly_chart")) == 1


def test_stock_board_history_known_has_no_caption(full_db, monkeypatch):
    at = open_page(full_db, monkeypatch, "stock", ticker="AAAA")
    assert "Board history unknown" not in texts(at)


# --- Live vs backtest --------------------------------------------------------


def test_live_too_early(full_db, monkeypatch):
    con = duckdb.connect(str(full_db))
    con.execute("DELETE FROM marts.fct_signal WHERE status = 'closed'")
    con.close()
    at = open_page(full_db, monkeypatch, "live")
    page = texts(at)
    assert "Too early to say" in page
    assert "No live trade has closed yet" in page
    # BBBB's exit has fired already, so the first result is close.
    assert "1 held position is waiting to be sold" in page
    assert "promised" not in " ".join(drawings_on(at))


def test_live_says_when_the_first_result_is_due(full_db, monkeypatch):
    con = duckdb.connect(str(full_db))
    con.execute(
        "DELETE FROM marts.fct_signal WHERE status IN ('closed', 'exit_signalled')"
    )
    con.close()
    page = texts(open_page(full_db, monkeypatch, "live"))
    # Held 9 trading days of at most 20.
    assert "sold within 11 trading days at the latest" in page


def test_live_counts_what_became_of_each_signal(full_db, monkeypatch):
    at = open_page(full_db, monkeypatch, "live")
    assert [(m.label, m.value) for m in at.metric] == [
        ("Sent", "6"),
        ("Waiting", "2"),
        ("Not bought", "0"),
        ("Held", "2"),
        ("Closed", "2"),
    ]


def test_live_small_samples_show_numbers_with_a_warning(full_db, monkeypatch):
    at = open_page(full_db, monkeypatch, "live")
    page = texts(at)
    assert "Trend cross" in page
    assert "**Too few trades to judge:** 2 of 10 closed" in page
    assert "Live average +2.5%, promised +3.0%." in drawings_on(at)
    assert "2 trades: 1 won, 1 did not. Typical +2.5%." in drawings_on(at)
    assert "Won 50%, promised 55%" in page


def test_live_enough_trades_has_no_warning(fixture_db, tmp_path, monkeypatch):
    rows = ", ".join(
        "('donchian', 'AAAA', 'p2', '2026-10-01', 'closed', '2026-10-30',"
        " 0.01, 16, 0.5, 0.01)"
        for _ in range(10)
    )
    db = _copy(
        fixture_db,
        tmp_path,
        "INSERT INTO marts.fct_signal (strategy, ticker, params_key, signal_date,"
        " status, exit_date, net_return, oos_trades, win_rate, mean_net) VALUES "
        + rows,
    )
    page = texts(open_page(db, monkeypatch, "live"))
    assert "10 of 10 closed" not in page
    assert "**Too few trades to judge:** 2 of 10 closed" in page  # ma_cross only


def test_live_held_positions_are_not_mixed_with_results(full_db, monkeypatch):
    at = open_page(full_db, monkeypatch, "live")
    page = texts(at)
    assert "Before fees and not final" in page
    assert "2 trades: 1 won, 1 did not. Typical +1.0%." in drawings_on(at)


def test_live_lists_the_closed_trades(full_db, monkeypatch):
    at = open_page(full_db, monkeypatch, "live")
    assert stock_links(at) == [("AAAA", "ma_cross"), ("BBBB", "ma_cross")]


def test_live_says_what_promised_means(full_db, monkeypatch):
    page = texts(open_page(full_db, monkeypatch, "live"))
    assert "what the digest quoted when it sent those same signals" in page


def test_live_without_signals(empty_signals_db, monkeypatch):
    at = open_page(empty_signals_db, monkeypatch, "live")
    assert "No live trade has closed yet" in texts(at)
    assert not drawings_on(at) or drawings_on(at) == ["0 of 10"]


# --- Strategies --------------------------------------------------------------


def test_strategies_compare_with_luck(full_db, monkeypatch):
    at = open_page(full_db, monkeypatch, "strategies")
    page = texts(at)
    assert "Trend cross" in page and "Breakout" in page
    assert "ma_cross" in page  # the digest's name for it
    # ma_cross: 1 qualifying stock, the two repeats gave 3 and 5.
    assert "1 stock passed; on random dates 3 to 5 would." in drawings_on(at)
    assert "Below the luck range" in page


def test_strategies_above_the_luck_range(fixture_db, tmp_path, monkeypatch):
    db = _copy(
        fixture_db,
        tmp_path,
        "UPDATE backtest.chance_baseline SET pairs_qualified = 0",
    )
    assert "Above the luck range" in texts(open_page(db, monkeypatch, "strategies"))


def test_strategies_unprofitable_rule_sends_nothing(full_db, monkeypatch):
    # bollinger's pair passes, but the strategy as a whole loses money.
    page = texts(open_page(full_db, monkeypatch, "strategies"))
    assert "loses money over all stocks together, so it sends no signals" in page


def test_strategies_say_why_nothing_qualified(full_db, monkeypatch):
    page = texts(open_page(full_db, monkeypatch, "strategies"))
    # donchian: 8 trades on its only stock; rsi_reversion: 20, but mean below 0.
    assert "No stock reached 15 trades" in page
    assert "No stock had both 15 trades and an average above zero" in page


def test_strategies_typical_next_to_average(full_db, monkeypatch):
    page = texts(open_page(full_db, monkeypatch, "strategies"))
    assert "3 trades, 67% won. Typical **+3.0%**, average +3.7%" in page


def test_strategies_show_each_year(full_db, monkeypatch):
    at = open_page(full_db, monkeypatch, "strategies")
    # ma_cross: three closed trades, all in 2025.
    assert "The average trade made money in **1 of 1** years" in texts(at)
    assert "Average per trade: 2025 +3.7%." in drawings_on(at)


def test_strategies_good_record_next_year(full_db, monkeypatch):
    con = duckdb.connect(str(full_db))
    for ticker, earlier, later in (("GOOD", 0.1, -0.04), ("POOR", -0.1, 0.02)):
        for year, value, count in ((2025, earlier, 5), (2026, later, 30)):
            con.execute(
                "INSERT INTO marts.fct_backtest_trade (strategy, ticker, entry_date,"
                " exit_date, exit_reason, net_return) SELECT 'ma_cross', ?,"
                " make_date(?, 6, 1), make_date(?, 6, 20), 'signal', ? FROM range(?)",
                [ticker, year, year, value, count],
            )
    con.close()
    page = texts(open_page(full_db, monkeypatch, "strategies"))
    assert "Does a good record carry over?" in page
    assert "**Trend cross:** yes in 0 of 1 years" in page
    # donchian has no year with enough trades on both sides.
    assert "**Breakout:** too few trades to tell" in page


def test_stock_record_points_to_the_carry_over_check(full_db, monkeypatch):
    at = open_page(full_db, monkeypatch, "stock", ticker="AAAA", strategy="ma_cross")
    assert "does not have to carry over" in texts(at)


def test_strategies_survivorship_and_parameters(full_db, monkeypatch):
    at = open_page(full_db, monkeypatch, "strategies")
    page = texts(at)
    assert "Delisted stocks included: 31." in page
    assert "no prices: 82 delisted stocks" in page
    assert "most of all for rules that buy after a fall" in page
    assert "Settings chosen each year" in page
    assert not any("different runs" in w.value for w in at.warning)


def test_strategies_explain_the_luck_range(full_db, monkeypatch):
    page = texts(open_page(full_db, monkeypatch, "strategies"))
    assert "random dates" in page and "2 times" in page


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
    assert common.pct(-0.0002, signed=True) == "0.0%"  # never "-0.0%"
    assert common.money(1234.5) == "Rp1,234" and common.money(None) == "n/a"
    assert common.read_params('{"x": 2}') == {"x": 2}
    assert common.read_params(None) == common.read_params(pd.NA) == {}


# --- the rule gate and the rules on trial -------------------------------------


def add_closed_trial_trades(db, count):
    """`count` more closed trades of +5% on one signal day."""
    with duckdb.connect(str(db)) as con:
        con.execute(
            """INSERT INTO marts.fct_trial_signal
                (strategy, ticker, signal_date, status, entry_date, exit_date,
                 net_return)
            SELECT 'rsi_weak_market', 'X' || i, '2026-11-18', 'closed',
                '2026-11-19', '2026-11-21', 0.05 FROM range(?) AS t(i)""",
            [count],
        )


@pytest.mark.parametrize("page", PAGES)
def test_pages_render_with_gate_and_trial(trial_db, monkeypatch, page):
    at = open_page(trial_db, monkeypatch, page, ticker="AAAA")
    assert common.DISCLAIMER in texts(at)


def test_strategies_say_whether_each_rule_passes(trial_db, monkeypatch):
    page = texts(open_page(trial_db, monkeypatch, "strategies"))
    assert "Rule test: **failed**, good in 2 of 4 years, needs 3" in page
    assert "Rule test: **failed**, not better than 99% of random-date runs" in page
    assert page.count("Rule test: **passed**") == 2  # donchian, rsi_weak_market
    # Only the new rule that passes is on trial; donchian still sends signals.
    assert page.count("On trial, not sent") == 1
    assert "Code name rsi_weak_market, not in the digest." in page
    assert "Code name volume_spike_calm, not in the digest." in page
    assert "ma_cross in the digest." in page


def test_strategies_without_a_gate_do_not_mention_it(full_db, monkeypatch):
    assert "Rule test" not in texts(open_page(full_db, monkeypatch, "strategies"))


def test_live_trial_block_says_too_early_below_twenty_closed(trial_db, monkeypatch):
    add_closed_trial_trades(trial_db, 16)  # 19 with the fixture's three
    page = texts(open_page(trial_db, monkeypatch, "live"))
    assert "Rules on trial, not sent" in page
    assert "Too early to say:** 19 of 20 closed" in page
    assert "Oversold bounce, weak market" in page
    assert "22 signals, 1 held, 19 closed" in page
    assert "IHSG over the same days" not in page
    assert "Sun 15 Nov 2026" in page


def test_live_trial_block_compares_once_enough_closed(trial_db, monkeypatch):
    add_closed_trial_trades(trial_db, 17)
    page = texts(open_page(trial_db, monkeypatch, "live"))
    assert "Too early to say:**" not in page
    assert "Won 95%" in page  # 19 of 20
    # (0.10 + 0.04 - 0.04 + 17 * 0.05) / 20
    assert "Average **+4.8%**" in page
    # 16 Nov: +7.0%. 18 Nov: (-0.04 + 17 * 0.05) / 18 = +4.5%. So about +5.75%.
    assert re.search(r"per signal day \*\*\+5\.[78]%\*\*", page)
    assert "IHSG over the same days +10.0%" in page
    # The digest's rules over the same time, for comparison.
    assert "**Trend cross:** won 100% of 1, average +2.0%" in page


def test_live_trial_without_a_closed_live_trade_has_no_empty_list(
    trial_db, monkeypatch
):
    add_closed_trial_trades(trial_db, 17)
    with duckdb.connect(str(trial_db)) as con:
        con.execute("DELETE FROM marts.fct_signal WHERE status = 'closed'")
    page = texts(open_page(trial_db, monkeypatch, "live"))
    assert "Won 95%" in page
    assert "The rules in the digest over the same time" not in page


def test_live_trial_says_when_a_rule_also_sends_signals(trial_db, monkeypatch):
    # donchian is an old rule that passes the gate: followed here, and its
    # qualified stocks still go into the digest.
    with duckdb.connect(str(trial_db)) as con:
        con.execute(
            "INSERT INTO marts.fct_trial_signal (strategy, ticker, signal_date,"
            " status) VALUES ('donchian', 'AAAA', '2026-12-04', 'signalled')"
        )
    page = texts(open_page(trial_db, monkeypatch, "live"))
    assert "They never reach the digest" not in page
    assert page.count("An older rule: the digest still sends it") == 1


def test_live_trial_without_a_signal_yet(trial_db, monkeypatch):
    with duckdb.connect(str(trial_db)) as con:
        con.execute("DELETE FROM marts.fct_trial_signal")
    page = texts(open_page(trial_db, monkeypatch, "live"))
    assert "Rules on trial, not sent" in page
    assert "No signal from a rule on trial yet" in page


def test_live_without_a_trial_does_not_mention_it(full_db, monkeypatch):
    assert "on trial" not in texts(open_page(full_db, monkeypatch, "live"))


def test_stock_new_rule_is_never_called_qualified(trial_db, monkeypatch):
    with duckdb.connect(str(trial_db)) as con:
        con.execute(
            """INSERT INTO marts.fct_backtest_trade
                (run_id, strategy, fold, ticker, entry_date, exit_date, exit_reason,
                 net_return)
            VALUES ('r2', 'volume_spike_calm', '2025', 'AAAA', '2025-03-03',
                '2025-03-10', 'time_stop', 0.02)"""
        )
    at = open_page(
        trial_db, monkeypatch, "stock", ticker="AAAA", strategy="volume_spike_calm"
    )
    page = texts(at)
    assert "Not sent: new rule under test" in page
    assert "Not qualified: qualified" not in page
    assert page.count("Qualified to signal") == 1  # Trend cross, further down
    assert "it sends nothing, whatever this stock's record" in page
    assert "Those three decide whether it may signal" not in page


def test_stock_old_rule_keeps_its_explanation(trial_db, monkeypatch):
    page = texts(
        open_page(trial_db, monkeypatch, "stock", ticker="AAAA", strategy="ma_cross")
    )
    assert "Qualified to signal" in page
    assert "Those three decide whether it may signal" in page


def test_stock_other_rules_call_a_new_rule_under_test(trial_db, monkeypatch):
    # rsi_weak_market has too few trades on AAAA, but as a new rule it sends
    # nothing on any stock, so its trade count is not the reason.
    page = texts(
        open_page(trial_db, monkeypatch, "stock", ticker="AAAA", strategy="ma_cross")
    )
    assert page.count("Not sent: new rule under test") == 2  # and volume_spike_calm
    weak = page.split("**Oversold bounce, weak market:**")[1].split("\n")[1]
    assert weak == "Not sent: new rule under test"


def test_stock_new_rule_with_too_few_trades_is_under_test(trial_db, monkeypatch):
    with duckdb.connect(str(trial_db)) as con:
        con.execute(
            """INSERT INTO marts.fct_backtest_trade
                (run_id, strategy, fold, ticker, entry_date, exit_date, exit_reason,
                 net_return)
            VALUES ('r2', 'rsi_weak_market', '2025', 'AAAA', '2025-03-03',
                '2025-03-10', 'time_stop', 0.02)"""
        )
    page = texts(
        open_page(
            trial_db, monkeypatch, "stock", ticker="AAAA", strategy="rsi_weak_market"
        )
    )
    assert "**Not sent: new rule under test**" in page
    assert "**Not qualified: too few trades (<15)**" not in page


def test_strategies_settings_say_new_rules_send_nothing(trial_db, monkeypatch):
    page = texts(open_page(trial_db, monkeypatch, "strategies"))
    assert (
        "'live' is what the daily signals use now, except for the new rules"
        " Oversold bounce, weak market and Volume spike, calm day, which send"
        " no signals."
    ) in page


def test_strategies_settings_without_new_rules(full_db, monkeypatch):
    page = texts(open_page(full_db, monkeypatch, "strategies"))
    assert "'live' is what the daily signals use now." in page
    assert "except for the new rules" not in page


def test_strategies_settings_with_one_new_rule(trial_db, monkeypatch):
    with duckdb.connect(str(trial_db)) as con:
        con.execute(
            "DELETE FROM backtest.rule_gate WHERE strategy = 'volume_spike_calm'"
        )
    page = texts(open_page(trial_db, monkeypatch, "strategies"))
    assert (
        "except for the new rule Oversold bounce, weak market, which sends no signals."
    ) in page


# --- Portfolio ----------------------------------------------------------------

NOT_RUN = "The simulation has not been run for the latest backtest yet."


def portfolio(db, monkeypatch, **params) -> AppTest:
    return open_page(db, monkeypatch, "portfolio", **params)


def test_portfolio_opens_on_the_digest(portfolio_db, monkeypatch):
    at = portfolio(portfolio_db, monkeypatch)
    page = texts(at)
    assert "What if you had followed this?" in page
    assert at.selectbox[0].value == "digest"
    assert "Rp100m became Rp96.0m" in page
    assert "The same in IHSG Rp69.0m" in page
    assert "Worst fall -40.0%" in page
    assert "Worst fall -46.0%" in page
    assert "1 Sep 2025 to 4 Dec 2026" in page
    assert "777" not in page  # the leftover run


def test_portfolio_answers_three_questions(portfolio_db, monkeypatch):
    page = texts(portfolio(portfolio_db, monkeypatch))
    assert "Did it make money? **No**" in page
    assert "Did it do better than IHSG? **Yes**" in page
    assert "Did picking by record beat random picks? **No**" in page
    assert "better than 930 of 1,000" in page

    page = texts(
        portfolio(portfolio_db, monkeypatch, portfolio="donchian", period="since_2023")
    )
    assert "Did it make money? **Yes**" in page
    assert "Did picking by record beat random picks? **Yes**" in page
    assert "better than 995 of 1,000" in page

    page = texts(
        portfolio(
            portfolio_db, monkeypatch, portfolio="donchian", period="since_digest"
        )
    )
    assert "Did it do better than IHSG? **No**" in page


def test_portfolio_with_too_little_history_gives_no_verdict(portfolio_db, monkeypatch):
    page = texts(portfolio(portfolio_db, monkeypatch, portfolio="rsi_weak_market"))
    assert (
        "Did picking by record beat random picks? **Too little history to tell**"
        in page
    )
    assert "of 1,000" not in page


def test_portfolio_warns_about_rules_on_trial(portfolio_db, monkeypatch):
    warning = (
        "Chosen after seeing these years, so this looks better than it is."
        " The silent trial is the fair test."
    )
    at = portfolio(portfolio_db, monkeypatch, portfolio="rsi_weak_market")
    assert warning in texts(at)
    at = portfolio(portfolio_db, monkeypatch, portfolio="donchian")
    assert warning not in texts(at)


def test_portfolio_offers_2023_for_rules_only(portfolio_db, monkeypatch):
    at = portfolio(portfolio_db, monkeypatch)
    assert [c.label for c in at.segmented_control] == [
        "Starting money (million rupiah)"
    ]
    at = portfolio(portfolio_db, monkeypatch, portfolio="donchian")
    [periods] = [c for c in at.segmented_control if c.label == "Period"]
    assert periods.options == ["Since 2023", "Since Sep 2025"]
    # The address of a rule's period does not fit the digest.
    at = portfolio(portfolio_db, monkeypatch, portfolio="digest", period="since_2023")
    assert "1 Sep 2025 to 4 Dec 2026" in texts(at)


def test_portfolio_amount_changes_every_number(portfolio_db, monkeypatch):
    at = portfolio(portfolio_db, monkeypatch, money="10")
    page = texts(at)
    # Short labels: five amounts must fit on one line of a phone.
    [amounts] = [c for c in at.segmented_control if "money" in c.label]
    assert amounts.options == ["10", "25", "50", "100", "250"]
    assert "Rp10m became Rp9.6m" in page
    assert "What Rp10m became since Sep 2025. IHSG: Rp6.9m." in page
    assert "The same in IHSG Rp6.9m" in page
    table = at.dataframe[0].value.set_index("portfolio")
    assert table.loc["The digest"].to_dict() == {
        "best": "Rp9.6m",
        "random": "Rp7.4m",
    }
    assert list(table.index) == [
        "The digest",
        "Breakout",
        "Oversold bounce, weak market",
    ]


def test_portfolio_choice_moves_into_the_address(portfolio_db, monkeypatch):
    at = portfolio(portfolio_db, monkeypatch)
    at.selectbox[0].select("donchian").run()
    assert not at.exception, at.exception
    assert at.query_params["portfolio"] in ("donchian", ["donchian"])
    assert "Rp100m became Rp50.0m" in texts(at)


def test_portfolio_ignores_a_wrong_address(portfolio_db, monkeypatch):
    at = portfolio(portfolio_db, monkeypatch, portfolio="x", period="y", money="3")
    assert "Rp100m became Rp96.0m" in texts(at)


def test_portfolio_shows_the_other_limits(portfolio_db, monkeypatch):
    at = portfolio(portfolio_db, monkeypatch, money="10")
    labels = [e.label for e in at.expander]
    assert labels == ["Other limits", "What this leaves out"]
    assert "With Rp100 million" in texts(at)
    limits = at.dataframe[1].value.set_index("stocks")
    assert limits.loc["10 stocks", "2 a day"] == "Rp96.0m"
    assert limits.loc["5 stocks", "1 a day"] == "Rp510.0m"


@pytest.mark.parametrize("why", ["no tables", "older run"])
def test_portfolio_before_the_first_simulation(trial_db, request, monkeypatch, why):
    db = trial_db
    if why == "older run":
        db = request.getfixturevalue("portfolio_db")
        with duckdb.connect(str(db)) as con:
            con.execute("UPDATE backtest.portfolio_results SET run_id = 'r1'")
    page = texts(portfolio(db, monkeypatch))
    assert NOT_RUN in page
    assert not re.search(r"Rp\d", page)


def test_portfolio_without_an_index_result_does_not_judge(portfolio_db, monkeypatch):
    with duckdb.connect(str(portfolio_db)) as con:
        con.execute(
            "UPDATE backtest.portfolio_results"
            " SET final_ihsg = NULL, worst_fall_ihsg = NULL"
        )
    page = texts(portfolio(portfolio_db, monkeypatch))
    assert "The same in IHSG n/a" in page
    assert "Did it do better than IHSG? **Not known**" in page
    assert "nan" not in page


def test_portfolio_says_what_happens_to_a_stock_that_stops_trading(
    portfolio_db, monkeypatch
):
    page = texts(portfolio(portfolio_db, monkeypatch))
    assert "A stock that stopped trading keeps its last price here" in page
    assert "each day, 9 of 10" in page  # the band is made day by day
