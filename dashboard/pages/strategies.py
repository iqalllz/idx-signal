"""Strategies: the phase 4 backtest report, sized for a phone.

Every number here is out-of-sample (trades on years the parameters were not
tuned on), read from the run the marts were built from.
"""

import streamlit as st

import common
import data
import queries

data.connect()  # fail early with a clear message if the data is unreachable
data_end = data.run(queries.data_end)

st.title("Strategies")

summary = data.run(queries.strategy_summary)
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

st.caption(
    "Qualifying = stocks where the strategy had at least"
    f" {queries.MIN_PAIR_TRADES} out-of-sample trades with a mean net return"
    " above 0. By chance = how many pairs qualified on average when the same"
    " trades were placed on random dates (20 repeats): a strategy is only"
    " interesting if it clearly beats chance. May signal = qualifying stocks of"
    " a strategy that is also profitable over all its trades; only these send"
    " live signals."
)

for row in summary.itertuples():
    with st.container(border=True):
        st.subheader(row.strategy)
        chance = (
            "n/a" if common.is_missing(row.chance_pairs) else f"{row.chance_pairs:.1f}"
        )
        grid = "n/a" if common.is_missing(row.grid_size) else str(int(row.grid_size))
        may_signal = f"**{row.pairs_may_signal}**"
        if not common.is_true(row.strategy_qualified):
            may_signal += " (strategy not profitable overall)"
        st.markdown(
            f"Mean per trade: **{common.pct(row.pooled_mean_net, signed=True)}**"
            f" (closed out-of-sample trades, after fees)  \n"
            f"Stocks tested: {row.pairs_tested}  \n"
            f"Qualifying: **{row.pairs_qualified}** vs {chance} by chance  \n"
            f"May signal: {may_signal}  \n"
            f"Parameter sets tried per tuning: {grid}"
        )

st.subheader("Parameters chosen")
st.caption(
    "Each year's set was tuned on the years before it only; 'live' is the set"
    " the daily signals use now."
)
folds = data.run(queries.fold_params)
st.dataframe(
    folds,
    hide_index=True,
    column_config={
        "strategy": st.column_config.TextColumn("Strategy"),
        "fold": st.column_config.TextColumn("Year"),
        "params_key": st.column_config.TextColumn("Parameters"),
    },
)

coverage = data.run(queries.coverage)
if not coverage.empty:
    run = coverage.iloc[0]
    st.warning(
        f"Survivorship: the backtest covers {run['stocks_tested']} stocks up to"
        f" {common.format_data_date(run['data_end'])}."
        f" {run['delisted_included']} delisted stocks are included, but"
        f" {run['delisted_without_prices']} delisted stocks have no prices and are"
        " left out, which can make results look better than they were."
        f" {run['board_history_unknown']} stocks have an unknown board history."
    )

common.footer(data_end)
