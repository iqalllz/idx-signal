"""Entry point: Streamlit Community Cloud runs this file."""

import streamlit as st

st.set_page_config(page_title="IDX signals", layout="centered")

page = st.navigation(
    [
        st.Page("pages/today.py", title="Today", url_path="today", default=True),
        st.Page("pages/stock.py", title="Stock", url_path="stock"),
        st.Page("pages/live.py", title="Live vs backtest", url_path="live"),
        st.Page("pages/strategies.py", title="Strategies", url_path="strategies"),
    ]
)
page.run()
