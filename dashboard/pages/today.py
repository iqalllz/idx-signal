"""Today (home): the latest digest's signals, each with its reason and record.

Most viewers arrive here or on the Stock page from the Telegram digest, on a
phone. Signals are listed in the digest's order (by ticker), never ranked: a
ranking would read as a recommendation.
"""

import streamlit as st

import common
import data
import drawings
import queries
import records
import rules

# Rows shown before the rest is folded away (a hundred positions can be held).
ROWS_SHOWN = 8

data.connect()  # fail early with a clear message if the data is unreachable
data_end = data.run(queries.data_end)
day = data.run(queries.latest_digest_day)

if day is None:
    st.title("Signals")
    st.info("No digest yet. The first one is sent after the next evening run.")
    common.footer(data_end)
    st.stop()

rows = data.run(queries.today_rows, day)
new = rows[rows["section"] == "new"]
to_sell = rows[rows["section"] == "exit"]
held = rows[rows["section"] == "open"]
prices = data.run(queries.signal_prices, day)
past = data.run(queries.past_returns)


# --- pieces of the page ---------------------------------------------------------


def returns_of(row) -> list:
    """Every past trade of this row's rule on this row's stock."""
    same = (past["ticker"] == row.ticker) & (past["strategy"] == row.strategy)
    return list(past.loc[same, "net_return"])


def stock_link(row, label: str) -> None:
    # A link styled as a button is easier to hit with a thumb than inline text.
    # st.page_link carries the query parameters (URL-encoded by Streamlit).
    st.page_link(
        "pages/stock.py",
        label=label,
        icon=":material/chevron_right:",
        icon_position="right",
        query_params={"ticker": row.ticker, "strategy": row.strategy},
    )


def record_line(record: records.Record) -> str:
    return (
        f"{record.trades} past trades, **{record.won} won**."
        f" Typical **{common.pct(record.typical, signed=True)}**,"
        f" average {common.pct(record.average, signed=True)}"
    )


def show_record(row) -> None:
    """The dots, the numbers in words, and what the average hides."""
    returns = returns_of(row)
    record = records.summarise(returns)
    quoted = common.record_text(row.oos_trades, row.win_rate, row.mean_net)
    if record is None:
        st.markdown(f"Record: {quoted}")
        return
    st.html(drawings.dot_strip(returns))
    st.markdown(record_line(record))
    if record.rests_on_one_trade:
        without = common.pct(record.without_best, signed=True)
        st.markdown(f":orange[Without its best trade the average is {without}]")
    if common.quoted_differs(row, record):
        st.caption(f"The digest quoted {quoted}, from the backtest at that time.")


def show_new(row) -> None:
    """One new signal as a card: what, why, and the record."""
    with st.container(border=True, gap="xsmall", height="stretch"):
        company = "" if common.is_missing(row.company_name) else row.company_name
        stock_link(row, f"**{row.ticker}** {company}")

        seen = prices[prices["ticker"] == row.ticker] if len(prices) else prices
        params = common.read_params(row.params_json)
        why = rules.why(row.strategy, params, seen) if len(seen) else ""
        thin = row.liquidity_label == "thin"
        badge = " :orange-badge[Thinly traded]" if thin else ""
        st.markdown(f"**{rules.name(row.strategy)}.** {why}{badge}")

        if not common.is_missing(row.last_close):
            price = f"Last close {common.money(row.last_close)}"
            if len(seen) and not common.is_missing(seen["return_1d"].iloc[-1]):
                move = common.pct(seen["return_1d"].iloc[-1], signed=True)
                price += f", {move} on the signal day"
            st.caption(price)
        show_record(row)


def show_held(row) -> None:
    """One held position in two lines."""
    words = [f"**{row.ticker}** {rules.name(row.strategy)}"]
    if not common.is_missing(row.days_held):
        longest = rules.max_days(row.strategy, common.read_params(row.params_json))
        # The day of the buy is day 1, and has days_held 0.
        words.append(f"day {int(row.days_held) + 1} of {longest}")
    if not common.is_missing(row.return_to_date):
        words.append(common.coloured(row.return_to_date))
    with st.container(gap=None):
        stock_link(row, ", ".join(words))
        record = records.summarise(returns_of(row))
        quoted = common.record_text(row.oos_trades, row.win_rate, row.mean_net)
        st.caption(record_line(record) if record else f"Record: {quoted}")


def show_finished(row) -> None:
    """One signal that ended: sold, or never bought."""
    name = f"**{row.ticker}** {rules.name(row.strategy)}"
    when = common.short_date(row.ended)
    # A link's label is cut off at the edge of a phone, so it has to stay short.
    if row.status == "closed":
        stock_link(row, f"{name}, {common.coloured(row.net_return)}, sold {when}")
        return
    with st.container(gap=None):
        stock_link(row, f"{name}, not bought")
        why_not = rules.NOT_FILLED.get(row.not_filled_reason, "not filled")
        st.caption(f"Signalled {when}: {why_not}")


def days_left(row) -> float:
    """Trading days until the rule sells at the latest; unknown goes last."""
    if common.is_missing(row.days_held):
        return float("inf")
    longest = rules.max_days(row.strategy, common.read_params(row.params_json))
    return longest - row.days_held


# --- the page -------------------------------------------------------------------

# Built by hand because %-d is not portable.
st.title(f"{day:%A} {day.day} {day:%B}")

index = data.run(queries.index_move)
if index is not None and index["date"] < day:
    # The newest index row can be empty until a later run fills it in.
    st.caption(
        "IHSG for this day is not in yet. On"
        f" {common.format_data_date(index['date'])} it closed at {index['close']:,.0f}."
    )
elif index is not None and index["date"] == day:
    move = common.pct(index["change"], signed=True)
    st.caption(f"IHSG {index['close']:,.0f}, {move}")
if data.run(queries.digest_is_late, day):
    st.warning(
        "This digest went out late: the open it says to buy at had already passed."
    )
if data_end is not None and data_end > day:
    st.info(
        f"Prices for {common.format_data_date(data_end)} are in, but its digest is"
        " not. Held positions below already use the newer prices."
    )

with st.container(horizontal=True, gap="small"):
    st.metric("New", len(new), width="content")
    st.metric("To sell", len(to_sell), width="content")
    st.metric("Held", len(held), width="content")

st.header("New entries")
if new.empty:
    st.write("None.")
else:
    st.caption(
        "Signalled at the close; the rule buys at the next open. Each dot is one"
        " past trade of that rule on that stock, after fees, in years the rule was"
        " not tuned on: losses left of the line, wins right. The triangle marks the"
        " typical (median) trade."
    )
    cards = list(new.itertuples())
    # Two per row on a desktop. Filling row by row (not column by column) keeps
    # the order right on a phone, where the columns end up under each other.
    for start in range(0, len(cards), 2):
        for column, row in zip(st.columns(2), cards[start : start + 2], strict=False):
            with column:
                show_new(row)

st.header("Exits")
if to_sell.empty:
    st.write("None.")
else:
    # An exit can wait several days (limit down, no trade), so no "next open".
    st.caption("Still held, and due to be sold as soon as it can be.")
    for row in to_sell.itertuples():
        show_held(row)
        reason = rules.EXIT_REASONS.get(row.exit_reason)
        if reason:
            st.caption(f"To be sold because {reason}.")

st.header("Held")
if held.empty:
    st.write("None.")
else:
    st.caption(
        "Change so far, before fees. The ones that must be sold first are on top."
    )
    waiting = sorted(held.itertuples(), key=lambda r: (days_left(r), r.ticker))
    for row in waiting[:ROWS_SHOWN]:
        show_held(row)
    if len(waiting) > ROWS_SHOWN:
        with st.expander(f"Show the other {len(waiting) - ROWS_SHOWN}"):
            for row in waiting[ROWS_SHOWN:]:
                show_held(row)

finished = list(data.run(queries.recent_results, day).itertuples())
if finished:
    st.header("Finished in the last two weeks")
    st.caption("Results after fees.")
    for row in finished[:ROWS_SHOWN]:
        show_finished(row)
    if len(finished) > ROWS_SHOWN:
        with st.expander(f"Show the other {len(finished) - ROWS_SHOWN}"):
            for row in finished[ROWS_SHOWN:]:
                show_finished(row)

common.footer(data_end)
