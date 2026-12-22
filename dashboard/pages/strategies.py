"""Strategies: do the rules beat luck? The phase 4 backtest, sized for a phone.

Every number here is out-of-sample (trades on years the parameters were not
tuned on), read from the run the marts were built from.
"""

import streamlit as st

import common
import data
import drawings
import queries
import records
import rules

data.connect()  # fail early with a clear message if the data is unreachable
data_end = data.run(queries.data_end)

st.title("Do the rules beat luck?")

summary = data.run(queries.strategy_summary)
yearly = data.run(queries.yearly_results)
gate = data.run(queries.rule_gate)
if summary.empty:
    # Before the first monthly backtest the tables do not exist yet.
    st.info("No backtest results yet.")
    common.footer(data_end)
    st.stop()

# The marts and backtest.* tables are replaced by the monthly run one after the
# other; for a short while they can come from different runs.
if not data.run(queries.runs_consistent):
    st.warning(
        "The backtest tables come from different runs; numbers may not match"
        " until the next monthly run."
    )

needed = queries.MIN_PAIR_TRADES
repeats = summary["luck_repeats"].max()
tries = "several" if common.is_missing(repeats) else f"{int(repeats)}"
st.caption(
    f"A stock passes a rule with at least {needed} past trades that made money on"
    " average, after fees. Some pass by luck, so the same trades were also placed"
    f" on random dates, {tries} times. The grey band runs from the fewest to the"
    " most stocks that passed that way. A rule is only interesting beyond it."
)

if not gate.empty:
    st.caption(
        "The rule test judges a whole rule instead of single stocks. A year is good if"
        " the rule made money per trade, and also when every signal day counts the"
        " same, because nobody can buy fifty stocks in one evening. A rule needs 3"
        " good years of the last 4, and must beat 99% of 1,000 runs with random dates on"
        " both counts."
    )

VERDICTS = {
    "above": ":green-badge[Above the luck range]",
    "inside": ":orange-badge[Inside the luck range]",
    "below": ":orange-badge[Below the luck range]",
    "unknown": ":gray-badge[Not compared with luck]",
    "none": ":gray-badge[No stock passed]",
}


def show_strategy(row) -> None:
    with st.container(border=True, gap="xsmall", height="stretch"):
        st.subheader(rules.name(row.strategy), anchor=False)
        verdict = records.luck_verdict(row.pairs_qualified, row.luck_low, row.luck_high)
        st.markdown(VERDICTS[verdict])
        st.markdown(rules.WHAT.get(row.strategy, ""))
        for tested in gate[gate["strategy"] == row.strategy].itertuples():
            if common.is_true(tested.passes):
                # An old rule that passes still sends its own signals.
                badge = " :blue-badge[On trial, not sent]" if tested.on_trial else ""
                st.markdown(f"Rule test: **passed**{badge}")
            else:
                st.markdown(f"Rule test: **failed**, {tested.fail_reason}")

        if verdict == "none" and row.pairs_enough_trades == 0:
            st.markdown(
                f"No stock reached {needed} trades, so none could pass and the rule"
                " sends no signals."
            )
        elif verdict == "none":
            st.markdown(
                f"No stock had both {needed} trades and an average above zero, so the"
                " rule sends no signals."
            )
        elif verdict != "unknown":
            st.html(
                drawings.luck_band(
                    int(row.pairs_qualified), int(row.luck_low), int(row.luck_high)
                )
            )
        if verdict != "none" and not common.is_true(row.strategy_qualified):
            st.markdown(
                "The rule loses money over all stocks together, so it sends no signals."
            )
        if row.trades:
            st.markdown(
                f"{row.trades:,} trades, {row.win_rate:.0%} won."
                f" Typical **{common.pct(row.median_net, signed=True)}**,"
                f" average {common.pct(row.pooled_mean_net, signed=True)}"
            )
        mine = yearly[yearly["strategy"] == row.strategy]
        if not mine.empty:
            good_years = int((mine["mean_net"] > 0).sum())
            st.markdown(
                f"The average trade made money in **{good_years} of {len(mine)}** years:"
            )
            st.html(
                drawings.year_bars(
                    list(zip(mine["year"], mine["mean_net"], strict=True))
                )
            )
        new = gate.loc[gate["strategy"] == row.strategy, "on_trial"].any()
        where = (
            f"Code name {row.strategy}, not in the digest."
            if new
            else f"{row.strategy} in the digest."
        )
        st.caption(f"{where} Tried on {row.pairs_tested} stocks.")


# Rules that send signals first, then by name.
cards = sorted(
    summary.itertuples(), key=lambda r: (-r.pairs_may_signal, rules.name(r.strategy))
)
for start in range(0, len(cards), 2):
    for column, row in zip(st.columns(2), cards[start : start + 2], strict=False):
        with column:
            show_strategy(row)

st.markdown(
    "When the average is far above the typical trade, a few large wins carry the"
    " result and most trades do worse than the average suggests."
)

# --- does a good record carry over? ---------------------------------------------

st.header("Does a good record carry over?", anchor=False)
st.caption(
    "Signals go to stocks where the rule did well before. This tests that idea: each"
    " year, stocks are split by their record up to 1 January (at least"
    f" {queries.MIN_RECORD_TRADES} trades; good = average above zero). 'Yes' means the"
    " good group then did better than the rest that year. A year counts only if both"
    f" groups made {queries.MIN_GROUP_TRADES} trades or more. It is a rough check: a"
    " few years cannot settle it."
)
carried = data.run(queries.record_check)
enough = carried[
    (carried["good_trades"] >= queries.MIN_GROUP_TRADES)
    & (carried["poor_trades"] >= queries.MIN_GROUP_TRADES)
]
for row in cards:
    years = enough[enough["strategy"] == row.strategy]
    if years.empty:
        answer = "too few trades to tell"
    else:
        yes = int((years["good_mean"] > years["poor_mean"]).sum())
        answer = f"yes in {yes} of {len(years)} years"
    st.markdown(f"**{rules.name(row.strategy)}:** {answer}")
if not enough.empty:
    with st.expander("The numbers"):
        st.dataframe(
            {
                "rule": [rules.name(s) for s in enough["strategy"]],
                "year": enough["year"].astype(str),
                # Fractions shown as percent points: short on a narrow screen.
                "good": enough["good_mean"] * 100,
                "poor": enough["poor_mean"] * 100,
            },
            hide_index=True,
            column_config={
                "rule": st.column_config.TextColumn("Rule"),
                "year": st.column_config.TextColumn("Year"),
                "good": st.column_config.NumberColumn("Good", format="%+.1f%%"),
                "poor": st.column_config.NumberColumn("Poor", format="%+.1f%%"),
            },
        )
        st.caption("Average return per trade in that year, after fees.")

# --- the details ----------------------------------------------------------------

with st.expander("Settings chosen each year"):
    # A new rule has 'live' settings too, but sends no daily signals with them.
    new_rules = sorted(
        gate.loc[gate["on_trial"].fillna(False).astype(bool), "strategy"]
    )
    used = "'live' is what the daily signals use now"
    if new_rules:
        names = " and ".join(rules.name(s) for s in new_rules)
        if len(new_rules) == 1:
            used += f", except for the new rule {names}, which sends no signals"
        else:
            used += f", except for the new rules {names}, which send no signals"
    st.caption(f"Each year's settings were tuned on the years before it only. {used}.")
    st.dataframe(
        data.run(queries.fold_params),
        hide_index=True,
        column_config={
            "strategy": st.column_config.TextColumn("Rule"),
            "fold": st.column_config.TextColumn("Year"),
            "params_key": st.column_config.TextColumn("Settings"),
        },
    )
    for row in summary.itertuples():
        if not common.is_missing(row.grid_size):
            st.caption(f"{row.strategy}: best of {int(row.grid_size)} combinations")

coverage = data.run(queries.coverage)
if not coverage.empty:
    run = coverage.iloc[0]
    st.warning(
        f"Survivorship: the backtest covers {run['stocks_tested']} stocks up to"
        f" {common.format_data_date(run['data_end'])}. Delisted stocks included:"
        f" {run['delisted_included']}. Left out because they have no prices:"
        f" {run['delisted_without_prices']} delisted stocks, which can make results"
        " look better than they were, most of all for rules that buy after a fall."
        " Stocks with an unknown board history:"
        f" {run['board_history_unknown']}."
    )

common.footer(data_end)
