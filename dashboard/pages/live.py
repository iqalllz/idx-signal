"""Live vs backtest: the honesty check.

Compares how live signals actually did with what the digest quoted when it
sent them (the out-of-sample record stored on each signal), not with the
latest monthly backtest, which is rewritten every month.
"""

import streamlit as st

import common
import data
import drawings
import queries
import rules

# Closed trades listed one by one at the bottom.
CLOSED_SHOWN = 20

data.connect()  # fail early with a clear message if the data is unreachable
data_end = data.run(queries.data_end)
results = data.run(queries.live_vs_backtest)
counts = data.run(queries.signal_counts)
held = data.run(queries.held_positions)
closed = data.run(queries.closed_trades)
trial_start = data.run(queries.trial_start)
on_trial = data.run(queries.trial_results)
gate = data.run(queries.rule_gate)
# Old rules that pass the gate are followed too, and still send their signals.
old_rules = set(gate.loc[~gate["on_trial"].fillna(True).astype(bool), "strategy"])


def first_result_due() -> str:
    """When the first live trade will close, at the latest."""
    waiting = int((held["status"] == "exit_signalled").sum())
    if waiting:
        noun = "position is" if waiting == 1 else "positions are"
        return f"{waiting} held {noun} waiting to be sold."
    left = [
        rules.max_days(row.strategy, common.read_params(row.params_json))
        - int(row.days_held)
        for row in held.itertuples()
        if not common.is_missing(row.days_held)
    ]
    if not left:
        return ""
    days = max(min(left), 1)
    noun = "day" if days == 1 else "days"
    return (
        f"The oldest held position is sold within {days} trading {noun} at the latest."
    )


st.title("Is it working live?")

# --- the answer first -----------------------------------------------------------

needed = queries.LIVE_MIN_TRADES
if counts["closed"] == 0:
    with st.container(border=True, gap="xsmall"):
        st.markdown(
            "**Too early to say.** No live trade has closed yet. A rule is judged"
            f" once {needed} of its trades have closed."
        )
        st.html(drawings.progress(0, needed))
        st.caption(first_result_due())
else:
    st.caption(
        "Live is the average of closed live trades, after fees. Promised is"
        " what the digest quoted when it sent those same signals. Each trade counts"
        " once on both sides."
    )
    judged = [r for r in results.itertuples() if r.live_closed > 0]
    for start in range(0, len(judged), 2):
        for column, row in zip(st.columns(2), judged[start : start + 2], strict=False):
            with column, st.container(border=True, gap="xsmall"):
                st.subheader(rules.name(row.strategy), anchor=False)
                if not common.is_true(row.enough):
                    st.markdown(
                        ":orange[**Too few trades to judge:**"
                        f" {row.live_closed} of {needed} closed]"
                    )
                    st.html(drawings.progress(row.live_closed, needed))
                if not common.is_missing(row.quoted_mean_net):
                    st.html(
                        drawings.promise_gap(row.live_mean_net, row.quoted_mean_net)
                    )
                wins = f"Won {row.live_win_rate:.0%}"
                if not common.is_missing(row.quoted_win_rate):
                    wins += f", promised {row.quoted_win_rate:.0%}"
                st.markdown(f"{wins}. {row.live_closed} closed trades:")
                mine = closed[closed["strategy"] == row.strategy]
                st.html(drawings.dot_strip(mine["net_return"]))

# --- the rules on trial -----------------------------------------------------------


def show_trial_rule(row) -> None:
    """One rule that is followed but never sent: its results so far."""
    needed = queries.TRIAL_MIN_TRADES
    with st.container(border=True, gap="xsmall"):
        st.subheader(rules.name(row.strategy), anchor=False)
        if row.strategy in old_rules:
            st.caption(
                "An older rule: the digest still sends it, for the stocks that"
                " qualified. Here it is followed on every stock."
            )
        noun = "signal" if row.signals == 1 else "signals"
        st.markdown(f"{row.signals} {noun}, {row.held} held, {row.closed} closed")
        if row.closed < needed:
            st.markdown(
                f":orange[**Too early to say:** {row.closed} of {needed} closed]"
            )
            st.html(drawings.progress(row.closed, needed))
            return
        st.markdown(
            f"Won {row.win_rate:.0%}."
            f" Average **{common.pct(row.mean_net, signed=True)}**,"
            f" per signal day **{common.pct(row.day_mean_net, signed=True)}**."
            f" IHSG over the same days {common.pct(row.ihsg_mean, signed=True)}"
        )


if trial_start is not None:
    st.header("Rules on trial, not sent", anchor=False)
    st.caption(
        f"Followed since {common.format_data_date(trial_start)} to see whether they"
        " work on days nobody had seen when they were chosen. Nothing here is sent."
        " 'Per signal day' counts every evening once, however many stocks it"
        " named."
    )
    trial_rules = on_trial[on_trial["kind"] == "trial"]
    if trial_rules.empty:
        st.info("No signal from a rule on trial yet.")
    for row in trial_rules.itertuples():
        show_trial_rule(row)
    sent = on_trial[(on_trial["kind"] == "live") & (on_trial["closed"] > 0)]
    judged = (trial_rules["closed"] >= queries.TRIAL_MIN_TRADES).any()
    if judged and not sent.empty:
        st.markdown("The rules in the digest over the same time:")
        for row in sent.itertuples():
            st.markdown(
                f"**{rules.name(row.strategy)}:** won {row.win_rate:.0%} of"
                f" {row.closed}, average {common.pct(row.mean_net, signed=True)}"
            )

# --- what became of the signals -------------------------------------------------

st.header("What became of each signal", anchor=False)
with st.container(horizontal=True, gap="small"):
    for label, name in (
        ("Sent", "sent"),
        ("Waiting", "waiting"),
        ("Not bought", "not_filled"),
        ("Held", "held"),
        ("Closed", "closed"),
    ):
        st.metric(label, counts[name], width="content")
st.caption(
    "Waiting: the buy is at the next open. Not bought: the rule could not buy, for"
    " example because the price opened at its upper limit."
)

if not held.empty:
    st.header("Held positions so far", anchor=False)
    st.caption("Before fees and not final, so not compared with the backtest.")
    strip = drawings.dot_strip(held["return_to_date"])
    if strip:
        st.html(strip)
        up = int((held["return_to_date"] > 0).sum())
        st.markdown(f"{up} of {len(held)} are up.")

if not closed.empty:
    st.header("Closed trades", anchor=False)
    for row in closed.head(CLOSED_SHOWN).itertuples():
        st.page_link(
            "pages/stock.py",
            label=f"**{row.ticker}** {rules.name(row.strategy)},"
            f" {common.coloured(row.net_return)},"
            f" sold {common.short_date(row.exit_date)}",
            icon=":material/chevron_right:",
            icon_position="right",
            query_params={"ticker": row.ticker, "strategy": row.strategy},
        )
    if len(closed) > CLOSED_SHOWN:
        st.caption(f"The newest {CLOSED_SHOWN} of {len(closed)}.")

common.footer(data_end)
