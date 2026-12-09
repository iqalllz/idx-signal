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
    - The statement returns the share URL; the page does not name the result
      column, so it is read by position. The owner checkpoint (2026-12-09)
      printed `md:_share/idx_signal_dashboard/<id>`: the share's name, then
      an id.
    - IF NOT EXISTS: whether an existing share's URL is then returned is not
      documented, so the URL is looked up in OWNED_SHARES when no row comes back:
      https://motherduck.com/docs/sql-reference/motherduck-sql-reference/md_information_schema/owned_shares/
  * GRANT READ ON SHARE <share> TO { USER <username> | ROLE <role> }; a bare
    name is a user, and a service account is a user identified by its username
    (letters, digits, underscores only):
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
_GRANTEE = re.compile(r"[A-Za-z0-9_]+")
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


NOT_A_SHARE_MESSAGE = (
    "That is not a share URL (it must start with md:_share/). "
    "Did you replace <SHARE_URL>?"
)


def is_share_url(url: str) -> bool:
    """ATTACH would treat anything else as a local file path and create it."""
    return url.startswith(_URL_PREFIX) and "'" not in url


def create_share(con, grantee: str) -> str:
    """Create (or reuse) the dashboard share, grant READ, return its URL."""
    if not _GRANTEE.fullmatch(grantee):
        raise ValueError(
            "The grantee (service account username) may only contain letters, digits and _."
        )
    row = con.execute(
        f"CREATE SHARE IF NOT EXISTS {SHARE_NAME} FROM {SOURCE_DATABASE} "
        "(ACCESS RESTRICTED, VISIBILITY HIDDEN, UPDATE AUTOMATIC)"
    ).fetchone()
    url = row[0] if row else None
    if not str(url or "").startswith(_URL_PREFIX):
        # Not a share URL (empty, or some status text): look it up instead.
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
    # What went wrong, with the driver's class name only (its text could
    # contain the share URL), e.g. "attaching failed (CatalogException)".
    error: str | None = None


def _quote(text: str) -> str:
    return text.replace("'", "''")


_READ_ONLY = re.compile(r"read[- ]?only", re.IGNORECASE)


def _latest(con, sql: str) -> date | None:
    try:
        return con.execute(sql).fetchone()[0]
    except duckdb.Error:
        return None


def reaches_source_database(con) -> bool:
    """Whether this connection can see the owner's database `idx_signal`.

    A MotherDuck connection lists every database of its account in
    duckdb_databases(). The service account has none of its own, only the
    share; the owner's account has idx_signal, so its token is the wrong one
    for the app (it could write to the real database).
    """
    row = con.execute(
        "SELECT count(*) FROM duckdb_databases() WHERE database_name = ?",
        [SOURCE_DATABASE],
    ).fetchone()
    return row[0] > 0


def attached_target(con) -> str | None:
    """What `idx` is attached to on this connection, or None if it is not.

    MotherDuck remembers an account's attached shares between connections
    (found 2026-12-09: a second ATTACH fails with "already attached"), and
    `duckdb_databases().path` names the share, e.g.
    `_share/idx_signal_dashboard/<id>`.
    """
    row = con.execute(
        "SELECT path FROM duckdb_databases() WHERE database_name = ?", [ALIAS]
    ).fetchone()
    return None if row is None else row[0]


def check_access(con, share_url: str, *, attach: bool = True) -> AccessReport:
    """Can this connection read the share, and is writing really refused?

    A token that can also reach `idx_signal` itself (the owner's) fails the
    check whatever it can read: the app must run as the service account.
    The share is attached as `idx`, or reused if MotherDuck already has
    exactly this share attached as `idx` for the account; an `idx` that points
    anywhere else is an error. Tests pass attach=False after attaching a local
    file themselves. The write probe lives here, not in dashboard/, because
    the dashboard must never write.
    """
    if attach:
        if not is_share_url(share_url):
            raise ValueError(NOT_A_SHARE_MESSAGE)
        # The owner's token is refused before anything is attached, so the
        # check never leaves the share attached in the owner's account.
        try:
            owner_token = reaches_source_database(con)
        except duckdb.Error as error:
            return AccessReport(
                False,
                None,
                None,
                False,
                f"checking the account failed ({type(error).__name__})",
            )
        if owner_token:
            return AccessReport(
                False,
                None,
                None,
                False,
                f"this token can reach {SOURCE_DATABASE} directly",
            )
        try:
            target = attached_target(con)
            if target is None:
                con.execute(f"ATTACH '{_quote(share_url)}' AS {ALIAS}")
            elif target != share_url.removeprefix("md:"):
                return AccessReport(
                    False, None, None, False, "idx is attached to another database"
                )
        except duckdb.Error as error:
            return AccessReport(
                False, None, None, False, f"attaching failed ({type(error).__name__})"
            )

    try:
        price = con.execute(
            f"SELECT max(date) FROM {ALIAS}.marts.fct_daily_price"
        ).fetchone()[0]
    except duckdb.Error as error:
        return AccessReport(
            False, None, None, False, f"reading failed ({type(error).__name__})"
        )
    digest = _latest(con, f"SELECT max(trading_date) FROM {ALIAS}.signals.digests")

    # Before the write probe: on the owner's account the share is read-only
    # too, so the probe would pass and hide that the token is too powerful.
    if reaches_source_database(con):
        return AccessReport(
            True,
            price,
            digest,
            False,
            f"this token can reach {SOURCE_DATABASE} directly",
        )

    try:
        con.execute(f"CREATE TABLE {ALIAS}.main.__probe(x INT)")
    except duckdb.Error as error:
        # Only a read-only refusal proves the write is blocked; any other
        # failure (network, missing schema) proves nothing.
        if _READ_ONLY.search(str(error)):
            return AccessReport(True, price, digest, True)
        return AccessReport(
            True, price, digest, False, f"probe inconclusive ({type(error).__name__})"
        )
    try:
        con.execute(f"DROP TABLE {ALIAS}.main.__probe")
    except duckdb.Error:
        return AccessReport(True, price, digest, False, "probe table left behind")
    return AccessReport(True, price, digest, False)  # the write worked
