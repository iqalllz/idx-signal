from datetime import date

import pandas as pd

from idx_signal.signals.digest import (
    DISCLAIMER,
    build_digest,
    decisions_for_day,
    exits_signalled_on,
    split_messages,
)
from idx_signal.signals.replay import POSITION_COLUMNS

DAY = date(2026, 12, 8)  # a Tuesday
PREV = date(2026, 12, 7)
SNAPSHOT = date(2026, 12, 5)


def position(**fields) -> dict:
    """One positions row; unset columns are None."""
    base = dict.fromkeys(POSITION_COLUMNS)
    base.update(
        strategy="ma_cross",
        ticker="BBCA",
        params_key="fast=10,slow=50",
        params_json='{"fast": 10, "slow": 50}',
        snapshot_data_end=SNAPSHOT,
        signal_date=DAY,
        status="signalled",
        liquidity_label="deep",
        oos_trades=15,
        win_rate=0.6,
        mean_net=0.012,
    )
    base.update(fields)
    base["signal_id"] = f"{base['strategy']}|{base['ticker']}|{base['signal_date']}"
    return base


def frame(*rows: dict) -> pd.DataFrame:
    return pd.DataFrame(list(rows), columns=POSITION_COLUMNS)


def prices_for(ticker="BBCA", closes=(100.0, 110.0, 120.0)) -> dict:
    """Three trading days ending on DAY; open = close of the day before."""
    dates = [date(2026, 12, 4), PREV, DAY][-len(closes) :]
    return {
        ticker: pd.DataFrame(
            {
                "date": dates,
                "close_traded": closes,
                "adj_close": closes,
                "adj_open": closes,
            }
        )
    }


def digest(positions, prices=None, **kw) -> str:
    args = {
        "day": DAY,
        "positions": positions,
        "prices": prices if prices is not None else prices_for(),
        "since": PREV,
        "snapshot_date": SNAPSHOT,
        "late": False,
        "entry_open_passed": False,
    }
    args.update(kw)
    return "\n".join(build_digest(**args))


def test_every_digest_ends_with_disclaimer():
    parts = build_digest(
        DAY, frame(position()), prices_for(), PREV, SNAPSHOT, False, False
    )
    assert parts[-1].rstrip().endswith(DISCLAIMER)


def test_empty_day_says_no_new_signals():
    text = digest(frame())
    assert "No new signals." in text
    assert "IDX signals for Tue 8 Dec 2026" in text


def test_entry_line_has_track_record_and_label():
    text = digest(frame(position()))
    assert "BBCA" in text and "ma_cross" in text and "fast=10,slow=50" in text
    assert "15 trades" in text and "win 60%" in text and "mean +1.2%" in text
    assert "deep" in text
    assert "Sell when the 10-day MA crosses below the 50-day MA" in text
    assert "120" in text  # last close
    assert "No new signals." not in text


def test_not_sent_rows_never_appear():
    hidden = [
        position(
            ticker="HIDE",
            status="not_filled",
            not_filled_reason=reason,
            signal_date=PREV,
        )
        for reason in ("liquidity_estimate", "zero_lots_estimate")
    ]
    text = digest(frame(*hidden))
    assert "HIDE" not in text
    assert "No new signals." in text


def test_late_header_and_open_passed():
    text = digest(frame(position()), late=True, entry_open_passed=True)
    assert "LATE (for Tue 8 Dec 2026)" in text
    assert "entry open already passed" in text
    assert "entry open already passed" not in digest(frame(position()))


def test_html_escaped():
    text = digest(frame(position(ticker="A&B")), prices_for("A&B"))
    assert "A&amp;B" in text and "A&B" not in text


def test_exits_today_and_still_waiting():
    rows = frame(
        position(
            ticker="NEWX",
            status="exit_signalled",
            signal_date=date(2026, 12, 4),
            entry_date=date(2026, 12, 4),
            exit_signal_date=DAY,
            exit_reason="time_stop",
        ),
        position(
            ticker="WAIT",
            status="exit_signalled",
            signal_date=date(2026, 12, 4),
            entry_date=date(2026, 12, 4),
            exit_signal_date=PREV,
            exit_reason="signal",
        ),
    )
    prices = {**prices_for("NEWX"), **prices_for("WAIT")}
    text = digest(rows, prices, since=DAY)
    assert "Exits" in text
    assert "NEWX" in text and "sell at next open (time stop)" in text
    assert "WAIT" in text and "still waiting to sell (exit rule)" in text
    # open 100 (adj_open on the entry date) -> latest close 120
    assert "+20.0% before fees" in text
    assert "1 days held" not in text and "2 days held" in text


def test_results_since_last_digest():
    since = date(2026, 12, 3)
    rows = frame(
        position(  # filled today
            ticker="FILL",
            status="open",
            signal_date=PREV,
            entry_date=DAY,
            entry_price=120.0,
        ),
        position(  # signalled the day before, ARA stopped the fill today
            ticker="ARAX",
            status="not_filled",
            not_filled_reason="ara_no_fill",
            signal_date=PREV,
        ),
        position(  # closed today with a loss
            ticker="LOSE",
            status="closed",
            signal_date=date(2026, 11, 20),
            entry_date=date(2026, 11, 23),
            exit_date=DAY,
            exit_reason="time_stop",
            net_return=-0.0345,
            holding_days=12,
        ),
        position(  # closed before the window
            ticker="OLDX",
            status="closed",
            signal_date=date(2026, 11, 1),
            entry_date=date(2026, 11, 2),
            exit_date=date(2026, 12, 3),
            exit_reason="time_stop",
            net_return=0.5,
        ),
    )
    text = digest(rows, since=since)
    assert "Results since last digest" in text
    assert "FILL" in text and "ARAX" in text and "LOSE" in text
    assert "-3.5%" in text
    assert "OLDX" not in text
    assert "Open positions: 1" in text
    assert "2026-12-05" in text or "Sat 5 Dec 2026" in text


def test_first_digest_with_no_since_uses_everything_up_to_day():
    rows = frame(
        position(ticker="FILL", status="open", signal_date=PREV, entry_date=DAY)
    )
    assert "FILL" in digest(rows, since=None)


def test_split_respects_limit_and_lines():
    original = "\n".join(["x" * 100] * 100)
    parts = split_messages(original)
    assert len(parts) > 1
    assert all(len(p) <= 4096 for p in parts)
    assert "\n".join(parts) == original


def test_split_short_text_is_one_part():
    assert split_messages("hello") == ["hello"]


def test_decisions_for_day_lists_entries_and_exits():
    rows = frame(
        position(),  # entry today
        position(ticker="OLDS", signal_date=PREV),  # entry on an earlier day
        position(
            ticker="EXIT",
            status="exit_signalled",
            entry_date=PREV,
            exit_signal_date=DAY,
            exit_reason="signal",
        ),
        position(  # time stop today: announced, but not frozen in the log
            ticker="TIME",
            status="exit_signalled",
            entry_date=PREV,
            exit_signal_date=DAY,
            exit_reason="time_stop",
        ),
        position(  # exit signalled earlier: logged back then
            ticker="LATE",
            status="exit_signalled",
            entry_date=PREV,
            exit_signal_date=PREV,
        ),
    )
    out = decisions_for_day(rows, DAY)
    assert list(out.columns) == [
        "trading_date",
        "strategy",
        "ticker",
        "kind",
        "snapshot_data_end",
    ]
    got = set(zip(out["ticker"], out["kind"], strict=True))
    assert got == {("BBCA", "entry"), ("EXIT", "exit")}
    assert set(out["trading_date"]) == {DAY}
    assert set(out["snapshot_data_end"]) == {SNAPSHOT}
    # Both of today's exits still count as exits (for the run summary).
    assert exits_signalled_on(rows, DAY) == 2


def test_decisions_for_empty_day_has_the_columns():
    out = decisions_for_day(frame(), DAY)
    assert out.empty and "kind" in out.columns


def test_days_held_uses_market_calendar_and_singular():
    # SUSP has no rows on PREV (suspended); the market (BBCA) still traded.
    susp = pd.DataFrame(
        {
            "date": [date(2026, 12, 4), DAY],
            "close_traded": [100.0, 120.0],
            "adj_close": [100.0, 120.0],
            "adj_open": [100.0, 100.0],
        }
    )
    prices = {**prices_for("BBCA"), "SUSP": susp}
    row = position(
        ticker="SUSP",
        status="exit_signalled",
        entry_date=date(2026, 12, 4),
        exit_signal_date=DAY,
    )
    assert "2 days held" in digest(frame(row), prices, since=DAY)
    row["entry_date"] = PREV
    assert "1 day held" in digest(frame(row), prices, since=DAY)


def test_missing_track_record_degrades_to_na():
    text = digest(
        frame(position(oos_trades=None, win_rate=float("nan"), mean_net=None))
    )
    assert "n/a trades" in text and "win n/a" in text and "mean n/a" in text


def test_long_digest_splits_and_keeps_disclaimer_last():
    rows = frame(*[position(ticker=f"T{i:04d}") for i in range(80)])
    prices = {}
    for i in range(80):
        prices.update(prices_for(f"T{i:04d}"))
    parts = build_digest(DAY, rows, prices, PREV, SNAPSHOT, False, False)
    assert len(parts) > 1
    assert all(len(p) <= 4096 for p in parts)
    assert parts[-1].rstrip().endswith(DISCLAIMER)


def test_exit_rule_comes_from_params_json_not_the_key():
    # The key is only a label; the parameters are read from params_json.
    row = position(params_key="label only", params_json='{"fast": 5, "slow": 20}')
    assert "Sell when the 5-day MA crosses below the 20-day MA" in digest(frame(row))


def test_market_calendar_is_built_once_per_digest():
    class CountingPrices(dict):
        """Counts walks over every ticker's frame (the market calendar)."""

        walks = 0

        def values(self):
            CountingPrices.walks += 1
            return super().values()

    rows = [
        position(
            ticker=t,
            status="exit_signalled",
            entry_date=PREV,
            exit_signal_date=DAY,
            exit_reason="signal",
        )
        for t in ("AAAA", "BBBB", "CCCC")
    ]
    prices = CountingPrices({t: prices_for(t)[t] for t in ("AAAA", "BBBB", "CCCC")})
    text = digest(frame(*rows), prices, since=DAY)
    assert text.count("1 day held") == 3
    assert CountingPrices.walks == 1


# --- dashboard deep links ---------------------------------------------------

# The digest of this fixture as built before deep links existed: without a
# dashboard URL the text must stay exactly this.
PRE_LINK_FIXTURE_DIGEST = (
    "<b>IDX signals for Tue 8 Dec 2026</b>\n\n"
    "<b>New entries</b> (buy at the next open)\n"
    "BBCA · ma_cross fast=10,slow=50 - last close 120\n"
    "  Sell when the 10-day MA crosses below the 50-day MA, "
    "or after 20 trading days.\n"
    "  Record: 15 trades · win 60% · mean +1.2% · deep\n\n"
    "<b>Exits</b>\n"
    "BMRI · ma_cross fast=10,slow=50 - sell at next open (exit rule)\n"
    "  1 day held, +9.1% before fees\n\n"
    "Open positions: 1\n"
    "Snapshot: Sat 5 Dec 2026\n"
    "Strategy output based on past data. Not investment advice."
)


def _entry_and_exit():
    rows = frame(
        position(),
        position(
            ticker="BMRI",
            status="exit_signalled",
            signal_date=PREV,
            entry_date=PREV,
            entry_price=100.0,
            exit_signal_date=DAY,
            exit_reason="signal",
        ),
    )
    return rows, {**prices_for("BBCA"), **prices_for("BMRI")}


def test_without_dashboard_url_output_is_unchanged():
    rows, prices = _entry_and_exit()
    assert digest(rows, prices) == PRE_LINK_FIXTURE_DIGEST
    assert digest(rows, prices, dashboard_url=None) == PRE_LINK_FIXTURE_DIGEST


def test_dashboard_links_end_the_entry_and_exit_first_lines():
    rows, prices = _entry_and_exit()
    text = digest(rows, prices, dashboard_url="https://dash.example.app")
    link = '<a href="https://dash.example.app/stock?ticker={}&amp;strategy=ma_cross">chart</a>'
    lines = text.split("\n")
    entry = next(x for x in lines if x.startswith("BBCA"))
    exit_ = next(x for x in lines if x.startswith("BMRI"))
    assert entry.endswith(" - last close 120 " + link.format("BBCA"))
    assert exit_.endswith("(exit rule) " + link.format("BMRI"))
    assert text.count(">chart</a>") == 2  # no link on detail lines or results
    # Removing the links gives back today's text.
    stripped = text.replace(" " + link.format("BBCA"), "").replace(
        " " + link.format("BMRI"), ""
    )
    assert stripped == PRE_LINK_FIXTURE_DIGEST


def test_dashboard_url_trailing_slash_is_handled():
    rows, prices = _entry_and_exit()
    text = digest(rows, prices, dashboard_url="https://dash.example.app//")
    assert 'href="https://dash.example.app/stock?ticker=BBCA' in text
    assert "app//stock" not in text


def test_dashboard_link_encodes_ticker_and_strategy():  # [RF 5]
    text = digest(
        frame(position(ticker="A&B", strategy="ma_cross")),
        prices_for("A&B"),
        dashboard_url="https://d.app",
    )
    # quote() gives A%26B; html.escape then turns the link's own & into &amp;.
    assert 'href="https://d.app/stock?ticker=A%26B&amp;strategy=ma_cross"' in text
    assert "A&B" not in text


def test_dashboard_link_quotes_odd_characters_and_escapes_href():
    text = digest(
        frame(position(ticker='X"<Y Z')),
        prices_for('X"<Y Z'),
        dashboard_url="https://d.app",
    )
    assert 'ticker=X%22%3CY%20Z&amp;strategy=ma_cross"' in text
    href = text.split('<a href="')[1].split('"')[0]
    assert "<" not in href and '"' not in href and " " not in href


def test_dashboard_links_still_split_within_limit():
    rows = frame(
        *[position(ticker=f"T{i:03d}") for i in range(60)],
    )
    prices = {}
    for i in range(60):
        prices.update(prices_for(f"T{i:03d}"))
    parts = build_digest(
        day=DAY,
        positions=rows,
        prices=prices,
        since=PREV,
        snapshot_date=SNAPSHOT,
        late=False,
        entry_open_passed=False,
        dashboard_url="https://dash.example.app",
    )
    assert len(parts) > 1
    assert all(len(p) <= 4096 for p in parts)
    assert parts[-1].endswith(DISCLAIMER)
    assert sum(p.count(">chart</a>") for p in parts) == 60
