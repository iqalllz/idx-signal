"""Today page (stub): the real content arrives in a later task."""

import streamlit as st

import common
import data

data.connect()  # fail early with a clear message if the data is unreachable

st.title("Today")
st.write("Open positions and today's entries and exits will appear here.")
common.footer(None)
