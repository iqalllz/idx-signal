"""Today (home): the latest digest's entries, exits and open positions.

Most viewers arrive here or on the Stock page from the Telegram digest, on a
phone, so every row is one tappable link plus one short line of detail.
"""

import streamlit as st

import common
import data
import queries

data.connect()  # fail early with a clear message if the data is unreachable
data_end = data.run(queries.data_end)
day = data.run(queries.latest_digest_day)

# (section code from queries.today_rows, heading, what the section means)
SECTIONS = [
    ("new", "New entries", "Signalled on this day: buy at the next open."),
    # An exit can wait several days (limit down, no trade), so no "next open" here.
    ("exit", "Exits", "Still held; an exit has been signalled: sell when possible."),
    ("open", "Open positions", "Held, no exit signalled yet."),
]


def show_row(row) -> None:
    # A link styled as a button is easier to hit with a thumb than inline text.
    # st.page_link carries the query parameters (URL-encoded by Streamlit), so
    # the Stock page opens on this stock with this strategy chosen.
    st.page_link(
        "pages/stock.py",
        label=f"**{row.ticker}** · {row.strategy}",
        query_params={"ticker": row.ticker, "strategy": row.strategy},
    )
    details = []
    if not common.is_missing(row.liquidity_label):
        details.append(str(row.liquidity_label))
    if not common.is_missing(row.days_held):
        # Before fees: the fees are only known once the position is sold.
        details.append(
            f"held {int(row.days_held)} days,"
            f" {common.pct(row.return_to_date, signed=True)} so far before fees"
        )
    details.append(
        "record: " + common.record_text(row.oos_trades, row.win_rate, row.mean_net)
    )
    st.caption(" · ".join(details))


if day is None:
    st.title("Signals")
    st.info("No digest yet. The first one is sent after the next evening run.")
else:
    st.title(f"Signals for {common.format_data_date(day)}")
    st.caption(
        "Record = the stock and strategy's out-of-sample backtest: trades,"
        " share of winning trades, mean net return per trade."
    )
    rows = data.run(queries.today_rows, day)
    for code, heading, meaning in SECTIONS:
        st.subheader(heading)
        st.caption(meaning)
        section = rows[rows["section"] == code]
        if section.empty:
            st.write("None.")
        for row in section.itertuples():
            show_row(row)

common.footer(data_end)
