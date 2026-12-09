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

CACHE_SECONDS = 6 * 3600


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
        target = attached_target(con)
        if target is None:
            con.execute(f"ATTACH '{share_url}' AS idx")
        elif target != share_url.removeprefix("md:"):
            raise CloudConnectError("checking the attached share", ValueError())
    except duckdb.Error as error:
        raise CloudConnectError("attaching the share", error) from None
    return con


def attached_target(con) -> str | None:
    """What `idx` is attached to on this connection, or None if it is not.

    MotherDuck remembers an account's attached shares between connections, so
    after the first ATTACH the share is already there as `idx` on every new
    connection (a second ATTACH fails with "already attached"). Reuse it only
    if it is exactly our share: `duckdb_databases().path` names it, e.g.
    `_share/<share name>/<id>`.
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


@st.cache_data(ttl=CACHE_SECONDS)
def _cached(query_name: str, _query_fn: Callable, args: tuple):
    # A leading underscore tells Streamlit not to hash that parameter, so the
    # cache key is the query's name plus its arguments. The connection is not
    # passed in (it cannot be hashed); connect() hands back the shared one.
    # One cursor per call: a DuckDB connection is not safe to share between
    # threads, but cursors made from it are, and Streamlit sessions run in
    # separate threads.
    return _query_fn(connect().cursor(), *args)


def run(query_fn: Callable, *args):
    """Run `query_fn(cursor, *args)` and cache the result for 6 hours.

    Query functions must have unique names: the name is part of the cache key.
    """
    return _cached(query_fn.__name__, query_fn, args)
