"""Stock page: one rule on one stock. Why it fired, what is next, can it be trusted.

Opened from the digest with links like stock?ticker=BBCA&strategy=volume_spike.
The address always decides what is shown: the two boxes only change the address.
"""

import streamlit as st

import charts
import common
import data
import drawings
import queries
import records
import rules

RANGES = {"3M": 3, "6M": 6, "1Y": 12, "All": None}  # label -> months

data.connect()  # fail early with a clear message if the data is unreachable
data_end = data.run(queries.data_end)
companies = data.run(queries.companies).set_index("ticker")

# Upper-case and strip so "bbca " from a hand-typed link works too.
ticker = st.query_params.get("ticker", "").strip().upper()
known = ticker in companies.index

# --- search, always on top ------------------------------------------------------

# The key holds the ticker, so a new address gives a fresh box that shows it. With
# one fixed key the box would keep its old choice and undo the browser's Back.
choice = st.selectbox(
    "Search a stock",
    companies.index,
    index=companies.index.get_loc(ticker) if known else None,
    format_func=lambda t: f"{t}, {companies.at[t, 'name']}",
    placeholder="Ticker or company name",
    key=f"search-{ticker}",
)
if choice is not None and choice != ticker:
    # Another stock: the rule in the address belonged to the old one.
    st.query_params.from_dict({"ticker": choice})
    st.rerun()
if not known:
    st.title("Stock")
    if ticker:
        st.info("That ticker is not a listed stock. Search for one above.")
    else:
        st.info("Search for a stock to see its chart and record.")
    common.footer(data_end)
    st.stop()

company = companies.loc[ticker]
stats = data.run(queries.pair_stats, ticker)
trades = data.run(queries.backtest_trades, ticker)
signals = data.run(queries.live_signals, ticker)
prices = data.run(queries.prices, ticker, None)
gate = data.run(queries.rule_gate)
new_rules = set(gate.loc[gate["on_trial"].fillna(False).astype(bool), "strategy"])
special = common.is_true(company["is_special_monitoring"])

# --- header ---------------------------------------------------------------------

st.title(ticker)
about = str(company["name"])
if not common.is_missing(company["board"]):
    about += f", {company['board']} board"
st.caption(about)

traded = prices[prices["has_trade"].fillna(False).astype(bool)]
if not traded.empty:
    last = traded.iloc[-1]
    line = f"**{common.money(last['close_traded'])}**"
    if not common.is_missing(last["return_1d"]):
        line += f" {common.coloured(last['return_1d'])} on the day"
    st.markdown(line)
    if data_end is not None and last["date"] < data_end:
        st.caption(f"Last traded on {common.format_data_date(last['date'])}")
if special:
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

# --- which rule -----------------------------------------------------------------


def first_choice() -> str:
    """The rule to open with when the address names none.

    The one with the newest live signal, else one that may signal, else the
    one with the most past trades.
    """
    if not signals.empty:
        return signals.iloc[0]["strategy"]  # newest first
    allowed = stats[stats["may_signal"].fillna(False).astype(bool)]
    best = allowed if not allowed.empty else stats
    if not best.empty:
        return best.sort_values("trades", ascending=False).iloc[0]["strategy"]
    return options[0]


present = set(stats["strategy"]) | set(trades["strategy"]) | set(signals["strategy"])
options = sorted(present)
strategy = None
if options:
    wanted = st.query_params.get("strategy", "")
    shown = wanted if wanted in options else first_choice()
    strategy = st.selectbox(
        "Rule",
        options,
        index=options.index(shown),
        format_func=rules.name,
        key=f"rule-{ticker}-{shown}",
    )
    if strategy != wanted:
        # Keep the address in step, so a copied link opens the same view.
        st.query_params["strategy"] = strategy
    if strategy != shown:
        st.rerun()
    st.caption(rules.WHAT.get(strategy, ""))

# A trade still open when the backtest ended has no real result: it carries the
# last day as its exit date, but was never sold. It is left out everywhere.
my_trades = trades[
    (trades["strategy"] == strategy) & (trades["exit_reason"] != "open_at_end")
]
my_signals = signals[signals["strategy"] == strategy]


# --- the newest live signal -----------------------------------------------------


def show_signal(signal) -> None:
    """The newest live signal of this rule: where it stands and what is next."""
    params = common.read_params(signal.params_json)
    longest = rules.max_days(signal.strategy, params)
    fired = common.format_data_date(signal.signal_date)
    so_far = ""
    if not common.is_missing(signal.return_to_date):
        so_far = f"{common.coloured(signal.return_to_date)} so far, before fees"

    with st.container(border=True, gap="xsmall"):
        if signal.status == "signalled":
            st.markdown(f"**New signal, {fired}**")
        elif signal.status == "open" and not common.is_missing(signal.days_held):
            day = int(signal.days_held) + 1  # the day of the buy is day 1
            st.markdown(f"**Held, day {day} of {longest}**  \n{so_far}")
            st.html(drawings.progress(day, longest))
        elif signal.status == "open":
            st.markdown("**Held**")
        elif signal.status == "exit_signalled":
            reason = rules.EXIT_REASONS.get(signal.exit_reason, "an exit fired")
            st.markdown(
                f"**To be sold** as soon as it can be, because {reason}.  \n{so_far}"
            )
        elif signal.status == "closed":
            sold = common.format_data_date(signal.exit_date)
            result = common.coloured(signal.net_return)
            st.markdown(f"**Closed on {sold}**  \n{result} after fees")
        else:
            why_not = rules.NOT_FILLED.get(signal.not_filled_reason, "not filled")
            st.markdown(f"**Not bought** ({why_not}), signalled {fired}")

        up_to_signal = prices[prices["date"] <= signal.signal_date]
        why = rules.why(signal.strategy, params, up_to_signal)
        if why:
            st.markdown(f"**Why:** {why}")

        if signal.status == "signalled":
            close = common.money(signal.last_close)
            st.markdown(f"**Buy:** At the next open. Last close {close}.")
        elif not common.is_missing(signal.entry_price):
            bought = common.format_data_date(signal.entry_date)
            price = common.money(signal.entry_price)
            st.markdown(f"**Bought:** {bought} at {price}.")

        exit_rule = rules.exit_rule(signal.strategy, params)
        if exit_rule and signal.status in ("signalled", "open"):
            if signal.strategy == "volume_spike":
                exit_rule += " This rule has no stop-loss: a fall does not end it."
            st.markdown(f"**Exit:** {exit_rule}")

        if signal.status == "signalled" and not common.is_missing(signal.est_adv_share):
            start = "Thinly" if signal.liquidity_label == "thin" else "Well"
            millions = rules.POSITION_IDR / 1_000_000
            st.markdown(
                f"**Size:** {start} traded. The backtest's Rp{millions:.0f} million is"
                f" {signal.est_adv_share:.1%} of a normal day's trading."
            )


def status_label(row) -> str:
    """Whether this rule may send signals for this stock, with the reason."""
    # may_signal is the one flag the signal engine reads. A special
    # monitoring stock never signals, even when its numbers would qualify.
    if common.is_true(row.may_signal) and not special:
        return "Qualified to signal"
    if common.is_true(row.may_signal):
        return "Not qualified: special monitoring board"
    # A new rule sends nothing on any stock, so this stock's numbers (too few
    # trades, say) are never the reason. The query alone cannot tell a new
    # rule that falls short here, which is why the rule test decides.
    if row.strategy in new_rules or row.qualification_reason == "new rule under test":
        return "Not sent: new rule under test"
    return f"Not qualified: {row.qualification_reason}"


def check(passed: bool, words: str) -> None:
    """One yes/no line. The word says it; the colour only helps."""
    answer = ":green[**Yes.**]" if passed else ":orange[**No.**]"
    st.markdown(f"{answer} {words}")


def show_record(returns: list, pair) -> None:
    """Every past trade, four numbers, and five plain checks."""
    record = records.summarise(returns)
    if record is None:
        st.info("This rule has made no trades on this stock in the test years.")
        return
    st.html(drawings.dot_strip(returns))
    with st.container(horizontal=True, gap="small"):
        st.metric("Won", f"{record.won} of {record.trades}", width="content")
        for label, value in (
            ("Typical", record.typical),
            ("Average", record.average),
            ("Worst", record.worst),
        ):
            st.metric(label, common.pct(value, signed=True), width="content")
    if pair is None:
        return

    st.markdown(f"**{status_label(pair)}**")
    with st.container(gap="xsmall"):
        needed = queries.MIN_PAIR_TRADES
        check(
            pair.trades >= needed,
            f"Enough trades to judge: {pair.trades}, at least {needed} needed",
        )
        average = common.pct(pair.mean_net, signed=True)
        good_average = not common.is_missing(pair.mean_net) and pair.mean_net > 0
        check(good_average, f"Average above zero: {average}")
        check(
            common.is_true(pair.strategy_qualified),
            "The rule makes money over all stocks together",
        )
        if pair.strategy in new_rules:
            st.caption(
                "This is a new rule under test: it sends nothing, whatever this"
                " stock's record. Two more worth knowing:"
            )
        else:
            st.caption(
                "Those three decide whether it may signal. Two more worth knowing:"
            )
        if record.without_best is not None:
            without = common.pct(record.without_best, signed=True)
            check(
                record.without_best > 0,
                f"Still positive without its best trade: {without}",
            )
        rule_total, hold = pair.total_compounded, pair.buy_and_hold_return
        if not common.is_missing(rule_total) and not common.is_missing(hold):
            check(
                rule_total > hold,
                "Made more than holding the stock:"
                f" {common.pct(rule_total, signed=True)}"
                f" against {common.pct(hold, signed=True)}",
            )
    with st.expander("More numbers"):
        # exposure_pct is already in percent (0-100); the rest are fractions.
        exposure = (
            "n/a"
            if common.is_missing(pair.exposure_pct)
            else f"{pair.exposure_pct:.0f}%"
        )
        st.markdown(
            f"Largest fall from a peak {common.pct(pair.max_drawdown)}."
            f" In the market {exposure} of the time."
            f" IHSG over the same period {common.pct(pair.ihsg_return, signed=True)}."
        )


# --- the two halves: side by side on a desktop, under each other on a phone -------

left, right = st.columns([3, 2], gap="medium")

with left:
    if not my_signals.empty:
        show_signal(next(my_signals.itertuples()))  # newest first
    if prices.empty:
        st.info("No prices for this stock.")
    else:
        label = st.segmented_control(
            "Range", list(RANGES), default="3M", required=True, key="range"
        )
        # The whole history is loaded once per stock and cached, so changing the
        # range costs no query.
        figure = charts.price_chart(prices, my_trades, my_signals, RANGES[label])
        st.plotly_chart(figure, config=charts.CHART_CONFIG)
        st.caption(
            "Each coloured line is one trade, from buy to sell: green won and red"
            " lost in the backtest, blue is live. Bars are the volume; blue marks a"
            " signal day. Tap for details."
        )

with right:
    if strategy is None:
        st.info("No rule has been tested on this stock.")
    else:
        st.header("Has this worked before?", anchor=False)
        st.caption(
            "Every past trade of this rule on this stock, after fees, in years the"
            " rule was not tuned on. The triangle marks the typical (median) trade."
            " A good record does not have to carry over: the Strategies page tests it."
        )
        mine = stats[stats["strategy"] == strategy]
        pair = None if mine.empty else next(mine.itertuples())
        show_record(list(my_trades["net_return"]), pair)

# --- live history ---------------------------------------------------------------

if strategy is not None:
    st.header("Live signals", anchor=False)
    if my_signals.empty:
        st.write("No live signal from this rule on this stock yet.")
    for row in my_signals.itertuples():
        line = f"{common.format_data_date(row.signal_date)}: "
        if row.status == "closed":
            line += f"closed, {common.coloured(row.net_return)} after fees"
        elif row.status == "not_filled":
            line += "not bought"
        elif row.status == "signalled":
            line += "waiting for the next open"
        else:
            line += f"held, {common.coloured(row.return_to_date)} so far before fees"
        with st.container(gap=None):
            st.markdown(line)
            st.caption(
                "record when signalled: "
                + common.record_text(row.oos_trades, row.win_rate, row.mean_net)
            )

# --- the other rules ------------------------------------------------------------

others = stats[stats["strategy"] != strategy]
if not others.empty:
    st.header(f"Other rules on {ticker}", anchor=False)
    # Plain text, not links: Streamlit does not change the address for a link to
    # the page it is on, so a copied address would open the wrong rule.
    st.caption("Pick one in the Rule box above to see it.")
    for row in others.itertuples():
        line = f"**{rules.name(row.strategy)}:** {row.trades} trades"
        if not common.is_missing(row.mean_net):
            line += f", average {common.pct(row.mean_net, signed=True)}"
        st.markdown(f"{line}  \n:gray[{status_label(row)}]")

common.footer(data_end)
