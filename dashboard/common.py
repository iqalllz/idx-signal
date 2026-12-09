"""Pieces every page shares: the disclaimer and the footer."""

from datetime import date

import pandas as pd
import streamlit as st

# Repeated here from the pipeline package's digest module on purpose: that
# package pulls in dbt and Dagster, which the cloud install must not need. A
# test checks that the two strings stay equal.
DISCLAIMER = "Strategy output based on past data. Not investment advice."


def format_data_date(day: date) -> str:
    """'Mon 8 Dec 2026'. Built by hand because %-d is not portable."""
    return f"{day:%a} {day.day} {day:%b %Y}"


def footer(data_end: date | None) -> None:
    """Disclaimer, plus how fresh the data is when the page knows it."""
    st.divider()
    st.caption(DISCLAIMER)
    if data_end is not None:
        st.caption(f"Data up to {format_data_date(data_end)}")


def is_missing(value) -> bool:
    """None, NaN or pd.NA: pandas turns SQL NULLs into any of them, by column type."""
    return value is None or bool(pd.isna(value))


def pct(value, signed: bool = False) -> str:
    """0.021 -> '2.1%' (or '+2.1%' with signed); a missing value -> 'n/a'."""
    if is_missing(value):
        return "n/a"
    return f"{value:+.1%}" if signed else f"{value:.1%}"


def record_text(trades, win_rate, mean_net) -> str:
    """A pair's out-of-sample record in words: '20 trades, 60% wins, mean +2.0%'.

    Every signal on every page carries this next to it, so a reader never sees
    a signal without the evidence behind it.
    """
    if is_missing(trades):
        return "no out-of-sample record"
    wins = "n/a" if is_missing(win_rate) else f"{win_rate:.0%}"
    return f"{int(trades)} trades, {wins} wins, mean {pct(mean_net, signed=True)}"


def is_true(value) -> bool:
    """A flag column's value as a plain bool; a missing value counts as False."""
    return not is_missing(value) and bool(value)
