"""Portfolio: what limited money would have become by following the signals.

The simulation runs once a month (`idx portfolio`); this page only shows its result.
It opens on the digest. The choices live in the address, like on the Stock page.
"""

import streamlit as st

import charts
import common
import data
import queries
import rules

DIGEST = "digest"
SINCE_DIGEST = "since_digest"
MAIN_AMOUNT = 100_000_000

data.connect()  # fail early with a clear message if the data is unreachable
data_end = data.run(queries.data_end)

st.title("What if you had followed this?")

results = data.run(queries.portfolio_results)
if results.empty:
    st.info("The simulation has not been run for the latest backtest yet.")
    common.footer(data_end)
    st.stop()

# The limits of the main setting: fixed before the first run, never picked afterwards.
main = results[results["is_main"]].iloc[0]
same_limits = results[
    (results["max_positions"] == main["max_positions"])
    & (results["max_new_per_day"] == main["max_new_per_day"])
]
st.caption(
    f"At most {main['max_positions']} stocks, {main['max_new_per_day']} new buys a day,"
    " after fees. When there are more signals than places, the stock with the best"
    " record until then goes first."
)


def title_of(portfolio: str) -> str:
    return rules.DIGEST_NAME if portfolio == DIGEST else rules.name(portfolio)


def millions(value) -> str:
    """96_150_698 -> 'Rp96.2m': the exact rupiah would suggest too much precision."""
    if common.is_missing(value):
        return "n/a"
    return f"Rp{value / 1e6:,.1f}m"


def amount_name(rupiah: int) -> str:
    return f"Rp{rupiah / 1e6:.0f}m"


def choose(param: str, options: list[str], default: str, widget) -> str:
    """One choice, kept in the address so that a copied link opens the same view.

    The widget's key holds the choice, as on the Stock page: with one fixed key the
    box would keep its old value and undo the browser's Back.
    """
    wanted = st.query_params.get(param, "")
    shown = wanted if wanted in options else default
    value = widget(shown, f"{param}-{shown}")
    if value != wanted:
        st.query_params[param] = value
    if value != shown:
        st.rerun()
    return value


# --- the three choices ------------------------------------------------------------

amounts = {
    str(a // 1_000_000): a for a in sorted(same_limits["start_balance"].unique())
}
money = amounts[
    choose(
        "money",
        list(amounts),
        str(MAIN_AMOUNT // 1_000_000),
        lambda shown, key: st.segmented_control(
            "Starting money (million rupiah)",
            list(amounts),
            default=shown,
            required=True,
            key=key,
        ),
    )
]

names = sorted(results["portfolio"].unique(), key=lambda p: (p != DIGEST, title_of(p)))
portfolio = choose(
    "portfolio",
    names,
    names[0],
    lambda shown, key: st.selectbox(
        "Follow", names, index=names.index(shown), format_func=title_of, key=key
    ),
)
if portfolio == DIGEST:
    st.caption(
        "The signals the digest would have sent. Its list of stocks is made again on"
        " the 1st of every month, from what was known on that day."
    )
else:
    st.caption(rules.WHAT.get(portfolio, ""))

starts = (
    results[results["portfolio"] == portfolio]
    .drop_duplicates("period")
    .sort_values("start_date")
    .set_index("period")["start_date"]
)


def period_name(period: str) -> str:
    start = starts[period]
    return f"since {start:%b %Y}" if period == SINCE_DIGEST else f"since {start.year}"


periods = list(starts.index)
if len(periods) == 1:  # the digest had no list before its first month
    period = periods[0]
else:
    period = choose(
        "period",
        periods,
        SINCE_DIGEST if SINCE_DIGEST in periods else periods[0],
        lambda shown, key: st.segmented_control(
            "Period",
            periods,
            default=shown,
            required=True,
            format_func=lambda p: period_name(p).replace("since", "Since"),
            key=key,
        ),
    )

in_period = same_limits[
    (same_limits["period"] == period) & (same_limits["start_balance"] == money)
].set_index("portfolio")
chosen = in_period.loc[portfolio]

gate = data.run(queries.rule_gate)
if gate.loc[gate["strategy"] == portfolio, "on_trial"].any():
    st.warning(
        "Chosen after seeing these years, so this looks better than it is."
        " The silent trial is the fair test."
    )

# --- the result -------------------------------------------------------------------

with st.container(horizontal=True, gap="large"):
    for label, final, fall in (
        (
            f"{amount_name(money)} became",
            chosen["final_best"],
            chosen["worst_fall_best"],
        ),
        ("The same in IHSG", chosen["final_ihsg"], chosen["worst_fall_ihsg"]),
    ):
        with st.container(width="content", gap="xxsmall"):
            st.metric(label, millions(final), width="content")
            st.markdown(f"{common.coloured(final / money - 1)}")
            st.caption(f"Worst fall {common.pct(fall)}")

daily = data.run(queries.portfolio_daily, portfolio, period, int(money))
st.plotly_chart(charts.balance_chart(daily), config=charts.CHART_CONFIG)
st.caption(
    f"Million rupiah, {chosen['start_date'].day} {chosen['start_date']:%b %Y} to"
    f" {chosen['end_date'].day} {chosen['end_date']:%b %Y}. The grey band holds, on"
    " each day, 9 of 10 runs that picked among the same signals by chance."
)


def answer(question: str, yes: bool, detail: str = "") -> None:
    st.markdown(f"{question} **{'Yes' if yes else 'No'}**{detail}")


answer("Did it make money?", chosen["final_best"] > money)
if common.is_missing(chosen["final_ihsg"]):
    st.markdown("Did it do better than IHSG? **Not known**")
else:
    answer("Did it do better than IHSG?", chosen["final_best"] > chosen["final_ihsg"])
question = "Did picking by record beat random picks?"
if chosen["verdict"] == "too little history":
    st.markdown(f"{question} **Too little history to tell**")
    st.caption("Fewer than half of the stocks it bought had 5 earlier trades.")
else:
    runs = int(chosen["random_runs"])
    beaten = round(chosen["beaten_share"] * runs)
    answer(
        question,
        chosen["verdict"] == "helps",
        f" (better than {beaten:,} of {runs:,})",
    )
    st.caption(
        f"Yes needs more than {round(0.99 * runs):,} of {runs:,}: one lucky order of"
        " buys can come close."
    )
if chosen["trades_taken"]:
    won = ""
    if not common.is_missing(chosen["win_rate"]):
        won = f", {chosen['win_rate']:.0%} of the finished ones won"
    st.markdown(
        f"It bought {chosen['trades_taken']:,} times{won}. It had to skip"
        f" {chosen['skipped_share']:.0%} of the signals."
    )

# --- all of them ------------------------------------------------------------------

st.header("All portfolios", anchor=False)
order = [name for name in names if name in in_period.index]
rows = in_period.loc[order]
st.dataframe(
    {
        "portfolio": [title_of(name) for name in order],
        "best": [millions(v) for v in rows["final_best"]],
        "random": [millions(v) for v in rows["final_random_p50"]],
    },
    hide_index=True,
    column_config={
        "portfolio": st.column_config.TextColumn("Follow"),
        "best": st.column_config.TextColumn("Best record"),
        "random": st.column_config.TextColumn("Random"),
    },
)
st.caption(
    f"What {amount_name(money)} became {period_name(period)}. IHSG:"
    f" {millions(chosen['final_ihsg'])}. Random is the middle one of the runs that"
    " picked by chance."
)

with st.expander("Other limits"):
    st.caption(
        f"{title_of(portfolio)}, {period_name(period)}. With Rp100 million,"
        " best record first. The limits above were fixed before the first run. If the"
        " results here are far apart, the result depends a lot on luck."
    )
    grid = results[
        (results["portfolio"] == portfolio)
        & (results["period"] == period)
        & (results["start_balance"] == MAIN_AMOUNT)
    ].pivot(index="max_positions", columns="max_new_per_day", values="final_best")
    st.dataframe(
        {
            "stocks": [f"{n} stocks" for n in grid.index],
            **{f"{n} a day": [millions(v) for v in grid[n]] for n in grid.columns},
        },
        hide_index=True,
        column_config={"stocks": st.column_config.TextColumn("At most")},
    )

with st.expander("What this leaves out"):
    st.markdown(
        "- The rules were chosen knowing 2023 to 2026, most of all the two new ones.\n"
        "- Settings are renewed once a year here, but every month in the digest.\n"
        "- A signal that could not be bought at the open is missing. In real life you"
        " might have picked it and missed another one.\n"
        "- Stocks under special monitoring are left out of the digest, but are included"
        " here, because their past board is unknown.\n"
        "- A stock that stopped trading keeps its last price here, and its place stays"
        " taken. In real life it may be worth nothing.\n"
        "- Stock results include dividends and IHSG does not, which favours the stocks a"
        " little.\n"
        "- Some delisted stocks have no prices, which flatters rules that buy after a"
        " fall."
    )

common.footer(data_end)
