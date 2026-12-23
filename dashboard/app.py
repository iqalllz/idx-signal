"""Entry point: Streamlit Community Cloud runs this file.

It sets up the page, draws the menu, and runs the page the address asks for.
"""

import streamlit as st

# An unexpected error shows only its type on the page, never its message or
# stack trace: a database driver's message can contain the share URL. Set
# here in code (not only in .streamlit/config.toml) because Streamlit
# Community Cloud's docs say a config file next to an entry point in a
# subfolder may not be read.
st.set_option("client.showErrorDetails", "type")

st.set_page_config(page_title="IDX signals", layout="wide")

# Streamlit serves its default page at "/" and ignores that page's url_path, so
# /today would open with a "Page not found" box. The default page is therefore
# a hidden twin: "/" and "/today" run the same script. ("home" is never seen;
# Streamlit only needs two different names.)
home = st.Page(
    "pages/today.py", title="Today", url_path="home", default=True, visibility="hidden"
)
today = st.Page("pages/today.py", title="Today", url_path="today")
stock = st.Page("pages/stock.py", title="Stock", url_path="stock")
live = st.Page("pages/live.py", title="Live vs backtest", url_path="live")
strategies = st.Page("pages/strategies.py", title="Strategies", url_path="strategies")
portfolio = st.Page("pages/portfolio.py", title="Portfolio", url_path="portfolio")

# The built-in menu is hidden: on a phone it folds away behind an icon.
page = st.navigation(
    [home, today, stock, live, strategies, portfolio], position="hidden"
)

# "wide" would stretch over a whole monitor. The outer container centres an
# inner one that is at most 1080 pixels wide (a phone simply uses its width).
with (
    st.container(horizontal=True, horizontal_alignment="center"),
    st.container(width=1080),
):
    with st.container(horizontal=True, gap="xxsmall", key="menu"):
        # On "/" the menu links to "/", so that Today is marked as open.
        st.page_link(home if page == home else today, label="Today")
        st.page_link(stock, label="Stock")
        st.page_link(live, label="Live")
        st.page_link(strategies, label="Strategies")
        st.page_link(portfolio, label="Portfolio")
    page.run()
