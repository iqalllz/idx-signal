"""Pieces every page shares: the disclaimer, the footer, and formatting."""

import json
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


def short_date(day: date) -> str:
    """'8 Dec', for lines that must fit on a phone."""
    return f"{day.day} {day:%b}"


def footer(data_end: date | None) -> None:
    """Disclaimer, plus how fresh the data is when the page knows it."""
    st.divider()
    words = DISCLAIMER
    if data_end is not None:
        words += f"  \nData up to {format_data_date(data_end)}"
    st.caption(words)


def is_missing(value) -> bool:
    """None, NaN or pd.NA: pandas turns SQL NULLs into any of them, by column type."""
    return value is None or bool(pd.isna(value))


def pct(value, signed: bool = False) -> str:
    """0.021 -> '2.1%' (or '+2.1%' with signed); a missing value -> 'n/a'."""
    if is_missing(value):
        return "n/a"
    text = f"{value:+.1%}" if signed else f"{value:.1%}"
    # A tiny move rounds to "-0.0%" or "+0.0%", which looks like a mistake.
    return "0.0%" if text in ("-0.0%", "+0.0%") else text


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


def money(value) -> str:
    """730.0 -> 'Rp730'; a missing value -> 'n/a'."""
    return "n/a" if is_missing(value) else f"Rp{value:,.0f}"


def coloured(value) -> str:
    """A signed percentage in the theme's green or red, for st.markdown."""
    if is_missing(value):
        return "n/a"
    colour = "green" if value > 0 else "red" if value < 0 else "gray"
    return f":{colour}[{pct(value, signed=True)}]"


def read_params(params_json) -> dict:
    """The strategy's parameters from their JSON text; {} when there are none."""
    return {} if is_missing(params_json) else json.loads(params_json)


def quoted_differs(row, record) -> bool:
    """Whether the digest quoted another record than the backtest shows now.

    The backtest is redone every month. A signal keeps the record that was
    quoted when it was sent, so the two can differ; the page then shows both.
    """
    if is_missing(row.oos_trades) or is_missing(row.mean_net):
        return False
    same_count = int(row.oos_trades) == record.trades
    return not same_count or abs(row.mean_net - record.average) > 0.0005
