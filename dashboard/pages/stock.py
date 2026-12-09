"""Stock page: one stock's chart, backtest record per strategy, live signals.

Opened from the digest with links like stock?ticker=BBCA&strategy=volume_spike.
Without a known ticker it shows a search box instead.
"""

import pandas as pd
import streamlit as st

import charts
import common
import data
import queries

data.connect()  # fail early with a clear message if the data is unreachable
data_end = data.run(queries.data_end)
companies = data.run(queries.companies).set_index("ticker")

# Upper-case and strip so "bbca " from a hand-typed link works too.
ticker = st.query_params.get("ticker", "").strip().upper()

# --- no known ticker: search -------------------------------------------------

if ticker not in companies.index:
    st.title("Stock")
    if ticker:
        st.info("That ticker is not a listed stock. Search for one below.")
    else:
        st.info("Search for a stock to see its chart and record.")
    choice = st.selectbox(
        "Stock",
        companies.index,
        index=None,
        format_func=lambda t: f"{t} — {companies.at[t, 'name']}",
        placeholder="Search a stock",
        key="search",
    )
    if choice is not None:
        # Putting the ticker in the URL makes the page shareable and lets the
        # rerun take the normal path below.
        st.query_params["ticker"] = choice
        st.rerun()
    common.footer(data_end)
    st.stop()

company = companies.loc[ticker]
stats = data.run(queries.pair_stats, ticker)
trades = data.run(queries.backtest_trades, ticker)
signals = data.run(queries.live_signals, ticker)

# --- header ------------------------------------------------------------------

st.title(ticker)
header = str(company["name"])
if not common.is_missing(company["board"]):
    header += f" · {company['board']} board"
st.caption(header)
if common.is_true(company["is_special_monitoring"]):
    st.warning("Special monitoring board: never sends signals")
if common.is_true(company["is_delisted"]):
    st.warning("Delisted: no longer traded on the exchange")
if any(common.is_true(v) for v in stats["board_history_unknown"]):
    # The warehouse knows only today's board, so the backtest could not tell
    # which board the stock was on in the past (see fct_strategy_performance).
    st.caption(
        "Board history unknown: the stock is on a special board now and may have"
        " traded under other rules before, so its backtest is less certain."
    )

# --- strategy choice ---------------------------------------------------------

present = set(stats["strategy"]) | set(trades["strategy"]) | set(signals["strategy"])
options = ["All", *sorted(present)]
wanted = st.query_params.get("strategy", "")
strategy = st.selectbox(
    "Strategy",
    options,
    index=options.index(wanted) if wanted in options else 0,
    key="strategy",
)
# Keep the URL in step with the choice, so a copied link opens the same view.
if strategy == "All":
    st.query_params.pop("strategy", None)
elif wanted != strategy:
    st.query_params["strategy"] = strategy


def only_chosen(frame: pd.DataFrame) -> pd.DataFrame:
    return frame if strategy == "All" else frame[frame["strategy"] == strategy]


# --- chart -------------------------------------------------------------------

# The whole history is loaded once per stock (and cached); the chart opens on
# the last 12 months and the 3M / 1Y / All buttons reach the rest.
prices = data.run(queries.prices, ticker, None)
if prices.empty:
    st.info("No prices for this stock.")
else:
    figure = charts.price_chart(
        prices, trades, signals, None if strategy == "All" else strategy
    )
    st.plotly_chart(figure, config=charts.CHART_CONFIG)
    # The chart has no legend (it would crowd a phone), so this says it all.
    st.caption(
        "Triangles up are entries, triangles down are exits. Green won, red"
        " lost, grey is still open. White outline: out-of-sample backtest"
        " trades. Dark outline: Live signals. Tap a marker for its details."
    )

# --- backtest record per strategy --------------------------------------------

st.subheader("Out-of-sample record")
chosen = only_chosen(stats)
if chosen.empty or chosen["trades"].sum() == 0:
    which = "" if strategy == "All" else f" with {strategy}"
    st.info(f"No out-of-sample trades for this stock{which}.")


def status_label(row) -> str:
    # may_signal is the one flag the signal engine reads. A special
    # monitoring stock never signals, even when its numbers would qualify.
    special = common.is_true(company["is_special_monitoring"])
    if common.is_true(row.may_signal) and not special:
        return "Qualified to signal"
    if common.is_true(row.may_signal):
        return "Not qualified: special monitoring board"
    return f"Not qualified: {row.qualification_reason}"


if not chosen.empty:
    # Percent columns are stored as fractions; showing them as percent points
    # with a printf format keeps them short (60%, +2.0%) on a narrow screen.
    table = pd.DataFrame(
        {
            "strategy": chosen["strategy"],
            "trades": chosen["trades"],
            "win_rate": chosen["win_rate"] * 100,
            "mean_net": chosen["mean_net"] * 100,
        }
    )
    st.dataframe(
        table,
        hide_index=True,
        placeholder="n/a",
        column_config={
            "strategy": st.column_config.TextColumn("Strategy"),
            "trades": st.column_config.NumberColumn("Trades"),
            "win_rate": st.column_config.NumberColumn("Wins", format="%.0f%%"),
            "mean_net": st.column_config.NumberColumn("Mean net", format="%+.1f%%"),
        },
    )
    # The verdict is the line people read first; as a table column it would be
    # cut off on a phone, so each strategy gets its own line instead.
    for row in chosen.itertuples():
        st.markdown(f"**{row.strategy}**: {status_label(row)}")
    st.caption(
        f"A pair qualifies with at least {queries.MIN_PAIR_TRADES} out-of-sample"
        " trades and a mean net return above 0, and only if the strategy's mean"
        " over all its closed out-of-sample trades is above 0 too."
        " Mean net = average return per trade after fees."
    )
    with st.expander("More numbers"):
        for row in chosen.itertuples():
            # exposure_pct is already in percent (0-100); the rest are fractions.
            exposure = (
                "n/a"
                if common.is_missing(row.exposure_pct)
                else f"{row.exposure_pct:.0f}%"
            )
            st.markdown(
                f"**{row.strategy}**: median {common.pct(row.median_net, signed=True)},"
                f" max drawdown {common.pct(row.max_drawdown)},"
                f" in the market {exposure} of the time;"
                f" buy and hold {common.pct(row.buy_and_hold_return, signed=True)},"
                f" IHSG {common.pct(row.ihsg_return, signed=True)} over the same period"
            )

# --- live signals ------------------------------------------------------------

st.subheader("Live signals")
live = only_chosen(signals)
if live.empty:
    st.write("No live signals for this stock yet.")
for row in live.itertuples():
    line = f"**{row.signal_date}** · {row.strategy} · {row.status.replace('_', ' ')}"
    if not common.is_missing(row.net_return):
        line += f" · net {common.pct(row.net_return, signed=True)}"
    elif not common.is_missing(row.return_to_date):
        line += f" · {common.pct(row.return_to_date, signed=True)} so far before fees"
    st.markdown(line)
    st.caption(
        "record when signalled: "
        + common.record_text(row.oos_trades, row.win_rate, row.mean_net)
    )

common.footer(data_end)
