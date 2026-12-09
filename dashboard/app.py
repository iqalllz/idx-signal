"""Entry point: Streamlit Community Cloud runs this file."""

import streamlit as st

# An unexpected error shows only its type on the page, never its message or
# stack trace: a database driver's message can contain the share URL. Set
# here in code (not only in .streamlit/config.toml) because Streamlit
# Community Cloud's docs say a config file next to an entry point in a
# subfolder may not be read.
st.set_option("client.showErrorDetails", "type")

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
