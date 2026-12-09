"""Live vs backtest: the honesty check.

Compares how live signals actually did with what the digest quoted when it
sent them (the out-of-sample record stored on each signal), not with the
latest monthly backtest, which is rewritten every month.
"""

import pandas as pd
import streamlit as st

import charts
import common
import data
import queries

data.connect()  # fail early with a clear message if the data is unreachable
data_end = data.run(queries.data_end)
results = data.run(queries.live_vs_backtest)

st.title("Live vs backtest")
st.caption(
    "Live = closed live trades, after fees. Quoted = the out-of-sample record"
    " the digest quoted when it sent those same signals; each closed live trade"
    " counts once in both (a trade without a quoted figure is left out of"
    " Quoted)."
)

if results.empty or results["live_closed"].sum() == 0:
    st.info("No closed live trades yet.")

if not results.empty:
    table = pd.DataFrame(
        {
            "strategy": results["strategy"],
            "live_closed": results["live_closed"],
            # Fractions shown as percent points: short on a narrow screen.
            "live_mean_net": results["live_mean_net"] * 100,
            "quoted_mean_net": results["quoted_mean_net"] * 100,
            "open_positions": results["open_positions"],
        }
    )
    st.dataframe(
        table,
        hide_index=True,
        placeholder="n/a",
        column_config={
            "strategy": st.column_config.TextColumn("Strategy"),
            "live_closed": st.column_config.NumberColumn("Closed"),
            "live_mean_net": st.column_config.NumberColumn(
                "Live mean", format="%+.1f%%"
            ),
            "quoted_mean_net": st.column_config.NumberColumn(
                "Quoted mean", format="%+.1f%%"
            ),
            "open_positions": st.column_config.NumberColumn("Open"),
        },
    )
    # A handful of trades says little either way; say so next to the numbers.
    for row in results.itertuples():
        if not common.is_true(row.enough):
            st.caption(
                f"{row.strategy}: too few trades to judge"
                f" (n < {queries.LIVE_MIN_TRADES})"
            )

    with st.expander("Win rates"):
        for row in results.itertuples():
            st.markdown(
                f"**{row.strategy}**: live {common.pct(row.live_win_rate)},"
                f" quoted {common.pct(row.quoted_win_rate)}"
            )

    closed = results[results["live_closed"] > 0]
    if not closed.empty:
        st.plotly_chart(
            charts.live_vs_backtest_chart(closed), config=charts.CHART_CONFIG
        )

common.footer(data_end)
