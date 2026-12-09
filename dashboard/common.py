"""Pieces every page shares: the disclaimer and the footer."""

from datetime import date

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
