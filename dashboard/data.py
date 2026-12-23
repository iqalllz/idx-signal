"""Database connection and cached query calls.

Two modes, chosen by the environment:
  * IDX_DASHBOARD_DB set -> open that DuckDB file read-only (local preview).
  * otherwise            -> MotherDuck, reading a share with a read-only token.

Both modes end with the data attached under the name `idx`, so every query
says `idx.marts.<table>` and works unchanged in either mode.
"""

import os
from collections.abc import Callable

import duckdb
import streamlit as st
from streamlit.errors import StreamlitSecretNotFoundError

import queries

CACHE_SECONDS = 6 * 3600

# How often the app asks which data it shows: the newest trading day, the backtest
# and the simulation (tiny queries). The answer is part of every cached query's key,
# so when a job adds a day or a result all pages refresh together instead of each
# query on its own 6-hour clock.
VERSION_SECONDS = 15 * 60

# Each stock page caches a few queries per ticker; this caps the memory used.
CACHE_ENTRIES = 200

# The owner's own database. The dashboard's account must not see it.
SOURCE_DATABASE = "idx_signal"


def _quote(text: str) -> str:
    """Escape a string for use inside a single-quoted SQL literal."""
    return text.replace("'", "''")


def _connect_local(path: str) -> duckdb.DuckDBPyConnection:
    # An in-memory connection plus ATTACH (instead of opening the file
    # directly) gives the database the alias `idx`, like the cloud mode.
    con = duckdb.connect()
    con.execute(f"ATTACH '{_quote(path)}' AS idx (READ_ONLY)")
    return con


class CloudConnectError(Exception):
    """Which step of the cloud connection failed, and the error's class name.

    Only these two words are shown on the page: never the driver's text,
    which can contain the share URL.
    """

    def __init__(self, step: str, error: Exception):
        super().__init__(f"{step}: {type(error).__name__}")
        self.step = step
        self.kind = type(error).__name__


def _connect_cloud() -> duckdb.DuckDBPyConnection:
    try:
        share_url = st.secrets["share_url"]
        token = st.secrets["motherduck_token"]
    except (KeyError, StreamlitSecretNotFoundError) as error:
        raise CloudConnectError("reading secrets", error) from None
    # The URL goes into SQL text (ATTACH takes no parameters), so only accept
    # the exact shape of a MotherDuck share.
    if not share_url.startswith("md:_share/") or "'" in share_url:
        raise CloudConnectError("checking share_url", ValueError())
    try:
        con = duckdb.connect("md:", config={"motherduck_token": token})
    except duckdb.Error as error:
        raise CloudConnectError("signing in to MotherDuck", error) from None
    try:
        owner = reaches_source_database(con)
    except duckdb.Error as error:
        raise CloudConnectError("checking the account", error) from None
    if owner:
        # The owner's token was pasted instead of the service account's: it
        # could write to the real database, so refuse to run with it.
        raise CloudConnectError("checking the account", ValueError())
    try:
        target = attached_target(con)
        if target is None:
            con.execute(f"ATTACH '{share_url}' AS idx")
        elif target != share_url.removeprefix("md:"):
            raise CloudConnectError("checking the attached share", ValueError())
    except duckdb.Error as error:
        raise CloudConnectError("attaching the share", error) from None
    return con


def reaches_source_database(con) -> bool:
    """Whether this connection can see the owner's database `idx_signal`.

    A MotherDuck connection lists every database of its account in
    duckdb_databases(). The service account has none of its own, only the
    share; the owner's account has idx_signal.
    """
    row = con.execute(
        "SELECT count(*) FROM duckdb_databases() WHERE database_name = ?",
        [SOURCE_DATABASE],
    ).fetchone()
    return row[0] > 0


def attached_target(con) -> str | None:
    """What `idx` is attached to on this connection, or None if it is not.

    MotherDuck remembers an account's attached shares between connections, so
    after the first ATTACH the share is already there as `idx` on every new
    connection (a second ATTACH fails with "already attached"). Reuse it only
    if it is exactly our share: `duckdb_databases().path` names it, e.g.
    `_share/idx_signal_dashboard/<id>`.
    """
    row = con.execute(
        "SELECT path FROM duckdb_databases() WHERE database_name = 'idx'"
    ).fetchone()
    return None if row is None else row[0]


@st.cache_resource
def connect() -> duckdb.DuckDBPyConnection:
    """One connection per app process, shared by every session."""
    local_path = os.environ.get("IDX_DASHBOARD_DB")
    try:
        if local_path:
            return _connect_local(local_path)
        return _connect_cloud()
    except duckdb.Error:
        # Local only: the path is the owner's own, so it is safe to show.
        st.error(f"Cannot open the local database: {local_path}")
        st.stop()
    except CloudConnectError as error:
        # The step and the error's class name help the owner fix the setup
        # (see docs/setup/dashboard.md, Troubleshooting); the driver's text
        # is never shown because it can contain the share URL.
        st.error(
            f"Cannot reach the data right now ({error.step} failed: {error.kind})."
        )
        st.stop()


@st.cache_data(ttl=VERSION_SECONDS, max_entries=1)
def _data_version():
    """Which data is on show, re-read every VERSION_SECONDS."""
    with connect().cursor() as cur:
        return queries.data_version(cur)


@st.cache_data(ttl=CACHE_SECONDS, max_entries=CACHE_ENTRIES)
def _cached(query_name: str, _query_fn: Callable, args: tuple, version):
    # A leading underscore tells Streamlit not to hash that parameter, so the
    # cache key is the query's name, its arguments and the data version. The
    # connection is not passed in (it cannot be hashed); connect() hands back
    # the shared one.
    # One cursor per call, closed when done: a DuckDB connection is not safe
    # to share between threads, but cursors made from it are, and Streamlit
    # sessions run in separate threads.
    with connect().cursor() as cur:
        return _query_fn(cur, *args)


def run(query_fn: Callable, *args):
    """Run `query_fn(cursor, *args)` and cache the result for up to 6 hours.

    Query functions must have unique names: the name is part of the cache key.
    A database error stops the page with the error's class name only: the
    driver's text can contain the share URL.
    """
    try:
        return _cached(query_fn.__name__, query_fn, args, _data_version())
    except duckdb.Error as error:
        st.error(f"Cannot load this data right now ({type(error).__name__}).")
        st.stop()
