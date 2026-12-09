"""Sharing the warehouse read-only with the dashboard, and checking it.

The dashboard (Streamlit Community Cloud) must read the marts but never write.
So the owner creates a MotherDuck *restricted, hidden* share of `idx_signal`
and grants READ on it to one service account; the app logs in as that account.

MotherDuck documentation this follows (read 2026-12-09):
  * CREATE SHARE (options, return value):
    https://motherduck.com/docs/sql-reference/motherduck-sql-reference/create-share/
    - `ACCESS RESTRICTED`: only the owner at first; others via GRANT.
    - `VISIBILITY HIDDEN`: reachable only by its URL, not listed.
    - `UPDATE AUTOMATIC`: changes publish by themselves (typically within
      5 minutes of a write), so nobody re-shares after the daily job.
    - The statement returns the share URL `md:_share/<db>/<token>`; the page
      does not name the result column, so it is read by position.
    - IF NOT EXISTS: whether an existing share's URL is then returned is not
      documented, so the URL is looked up in OWNED_SHARES when no row comes back:
      https://motherduck.com/docs/sql-reference/motherduck-sql-reference/md_information_schema/owned_shares/
  * GRANT READ ON SHARE <share> TO { USER <username> | ROLE <role> }; a bare
    name is a user, and a service account is a user identified by its username
    (letters, digits, underscores):
    https://motherduck.com/docs/sql-reference/motherduck-sql-reference/grant-access/
    https://motherduck.com/docs/key-tasks/service-accounts-guide/create-and-configure-service-accounts/
  * ATTACH <share URL> [AS name]: the attached database is read-only:
    https://motherduck.com/docs/sql-reference/motherduck-sql-reference/attach/
"""

import os
import re
from dataclasses import dataclass
from datetime import date

import duckdb

SHARE_NAME = "idx_signal_dashboard"
SOURCE_DATABASE = "idx_signal"
ALIAS = "idx"  # the name dashboard/data.py attaches the share under

# The grantee is written into SQL (GRANT cannot take a parameter): keep it plain.
_GRANTEE = re.compile(r"[A-Za-z0-9_.@-]+")
_URL_PREFIX = "md:_share/"

NO_TOKEN_MESSAGE = "MOTHERDUCK_TOKEN is not set. See docs/setup/dashboard.md."


def connect_with_token() -> duckdb.DuckDBPyConnection:
    """Open MotherDuck as whoever MOTHERDUCK_TOKEN belongs to.

    The token goes in the config, never in a string that could be printed.
    Errors carry fixed text only (the driver's text could echo the token).
    """
    token = os.environ.get("MOTHERDUCK_TOKEN")
    if not token:
        raise RuntimeError(NO_TOKEN_MESSAGE)
    try:
        return duckdb.connect("md:", config={"motherduck_token": token})
    except duckdb.Error:
        raise RuntimeError(
            "Cannot connect to MotherDuck: check MOTHERDUCK_TOKEN and your network."
        ) from None


def create_share(con, grantee: str) -> str:
    """Create (or reuse) the dashboard share, grant READ, return its URL."""
    if not _GRANTEE.fullmatch(grantee):
        raise ValueError(
            "The grantee may only contain letters, digits and _ . @ - characters."
        )
    row = con.execute(
        f"CREATE SHARE IF NOT EXISTS {SHARE_NAME} FROM {SOURCE_DATABASE} "
        "(ACCESS RESTRICTED, VISIBILITY HIDDEN, UPDATE AUTOMATIC)"
    ).fetchone()
    url = row[0] if row else None
    if not url:
        row = con.execute(
            "SELECT url FROM md_information_schema.owned_shares WHERE name = ?",
            [SHARE_NAME],
        ).fetchone()
        url = row[0] if row else None
    if not url or not str(url).startswith(_URL_PREFIX):
        raise RuntimeError("MotherDuck returned no share URL.")
    # An existing share keeps its settings; the grant is the part that changes.
    con.execute(f"GRANT READ ON SHARE {SHARE_NAME} TO {grantee}")
    return str(url)


@dataclass(frozen=True)
class AccessReport:
    can_read: bool
    latest_price_date: date | None
    latest_digest_date: date | None
    write_blocked: bool
    error: str | None = None  # driver class name when attaching failed


def _quote(text: str) -> str:
    return text.replace("'", "''")


def _attached(con) -> bool:
    return bool(
        con.execute(
            "SELECT count(*) FROM duckdb_databases() WHERE database_name = ?", [ALIAS]
        ).fetchone()[0]
    )


def _latest(con, sql: str) -> date | None:
    try:
        return con.execute(sql).fetchone()[0]
    except duckdb.Error:
        return None


def check_access(con, share_url: str) -> AccessReport:
    """Can this connection read the share, and is writing really refused?

    The share is attached as `idx` unless that alias is already attached
    (callers and tests may attach it themselves). The write probe belongs
    here, not in dashboard/, because the dashboard must never write.
    """
    try:
        if not _attached(con):
            con.execute(f"ATTACH '{_quote(share_url)}' AS {ALIAS}")
    except duckdb.Error as error:
        return AccessReport(False, None, None, False, type(error).__name__)

    try:
        price = con.execute(
            f"SELECT max(date) FROM {ALIAS}.marts.fct_daily_price"
        ).fetchone()[0]
    except duckdb.Error as error:
        return AccessReport(False, None, None, False, type(error).__name__)
    digest = _latest(con, f"SELECT max(trading_date) FROM {ALIAS}.signals.digests")

    try:
        con.execute(f"CREATE TABLE {ALIAS}.main.__probe(x INT)")
    except duckdb.Error:
        blocked = True
    else:
        blocked = False  # the write worked: the identity is too powerful
        try:
            con.execute(f"DROP TABLE {ALIAS}.main.__probe")
        except duckdb.Error:
            pass
    return AccessReport(True, price, digest, blocked)
