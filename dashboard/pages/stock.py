"""Stock page (stub): shows which ticker the link asked for."""

import streamlit as st

import common
import data

data.connect()  # fail early with a clear message if the data is unreachable

# Links look like /stock?ticker=BBCA. Upper-case so "bbca" works too.
ticker = st.query_params.get("ticker", "").upper()

st.title("Stock")
if ticker:
    st.write(f"Ticker: **{ticker}**")
else:
    st.write("No ticker chosen.")
common.footer(None)
