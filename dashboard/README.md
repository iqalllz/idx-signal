# Dashboard

A private, phone-first Streamlit app that only reads the warehouse. To run it locally against the laptop warehouse (no token needed): `IDX_DASHBOARD_DB=data/warehouse.duckdb uv run streamlit run dashboard/app.py`. On Streamlit Community Cloud the entry point is `dashboard/app.py` and only `dashboard/requirements.txt` is installed; the secrets `motherduck_token` and `share_url` are set in the app settings.
