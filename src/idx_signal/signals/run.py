"""The evening signal run behind `idx signals`: catch up, send, log, rebuild.

One run does, in order:
  1. Read everything it needs (prices, snapshots, the signals log), then
     close the connection: sending can take a while.
  2. Check the prices of the newest trading day are there. If not: fail, so
     the alert step fires.
  3. Work out the pending days: trading days after the first snapshot run
     (signals.snapshot_runs) and after the last sent digest. Normally that is
     just the newest trading day; after a missed evening it is every day
     since, oldest first, and all but the newest are marked LATE.
     Nothing pending on a weekend or holiday: a quiet run.
  4. For each pending day d, replay "as of d" (prices cut at d), build the
     digest, send it, and only then log it. Send first, log second: a crash
     in between can at worst send a day twice; the other order could log a
     digest nobody received, and it would never be sent.
  5. Replay once more on all data, replace signals.positions, and build the
     fct_signal mart with dbt.

The trading calendar is the IHSG dates: the index trades every day the
exchange is open, so its dates are the market's days.

Public output (the summary line) holds counts only, never tickers: the
Actions log of this repository is public.
"""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime

import duckdb
import pandas as pd

from idx_signal.backtest.data import load_companies, load_ihsg, load_prices
from idx_signal.backtest.rules import Rules
from idx_signal.backtest.walkforward import as_date
from idx_signal.signals import store
from idx_signal.signals.calendar import (
    check_freshness,
    first_missing_day,
    last_trading_day,
    load_holidays,
    next_open_passed,
    prices_due,
)
from idx_signal.signals.digest import (
    build_digest,
    decisions_for_day,
    exits_signalled_on,
    split_messages,
)
from idx_signal.signals.replay import POSITION_TYPES, replay
from idx_signal.transform import ensure_packages, run_dbt

# Separates digests in the --no-send preview, so days are easy to tell apart.
PREVIEW_RULE = "-" * 40


class SignalsFailed(RuntimeError):
    """The run cannot produce a digest; the message is safe to print publicly."""


@dataclass
class RunSummary:
    """What one run did, in counts only.

    status: "quiet" (weekend/holiday), "already_sent" (nothing pending),
    "waiting" (prices not in yet, not overdue), "sent" (digests went to
    Telegram) or "printed" (--no-send preview).
    vanished: logged entry decisions with no row in the final replay; should
    always be 0 (a non-zero count means the data changed under a sent digest).
    """

    status: str
    digests_sent: int = 0
    new_entries: int = 0
    exits: int = 0
    open_positions: int = 0
    note: str = ""
    vanished: int = 0
    digests_printed: int = 0  # --no-send only


@dataclass
class Inputs:
    """Everything read from the warehouse at the start of a run."""

    prices: dict[str, pd.DataFrame]
    trading_days: list[date]
    delisted: set[str]
    snapshots: pd.DataFrame
    # data_end of every snapshot run, oldest first, empty snapshots included.
    snapshot_ends: list[date]
    decisions: pd.DataFrame
    sent_days: set[date]  # days whose digest was sent (on trial: that were logged)


def build_with_packages(args: list[str], target: str) -> bool:
    """`dbt <args>` after making sure the dbt packages are installed."""
    ensure_packages()
    return run_dbt(args, target)


def run_signals(
    con_factory: Callable[[], duckdb.DuckDBPyConnection],
    *,
    today: date,
    send: bool,
    sender: Callable[[list[str]], int] | None,
    target: str,
    dbt: Callable[[list[str], str], bool] = build_with_packages,
    dashboard_url: str | None = None,
    now: datetime | None = None,
) -> RunSummary:
    """Send (or, with send=False, print) every pending digest; see the module doc.

    `today` is the evening the run works for (config.last_evening_jakarta, so
    a run at 05:00 gets the day before). It caps the data: rows after it are
    ignored, so `--date D` behaves as if the run happened on the evening of D.
    `now` (Jakarta time) warns when the next market open has already passed,
    and lets a run that finds no prices wait instead of failing while they
    are not yet due (calendar.prices_due). None means "right on that
    evening": missing prices then always fail. `dbt` is injectable so
    tests can skip the real build. `dashboard_url` adds `chart` links to the
    digests.
    """
    if send and sender is None:
        raise ValueError("send=True needs a sender")
    data = read_inputs(con_factory, today)

    latest = data.trading_days[-1] if data.trading_days else None
    holidays = load_holidays()
    freshness = check_freshness(today, latest, holidays)
    if freshness.status == "stale":
        # A run with the real clock may simply be early: Yahoo finishes a day
        # in the small hours, and GitHub often starts this run before that.
        # Wait for a later run until the oldest missing day is overdue.
        missing = first_missing_day(latest, last_trading_day(today, holidays), holidays)
        due = prices_due(missing)
        if now is not None and now < due:
            return RunSummary(
                status="waiting",
                note=(
                    f"prices for {missing} are not in yet; a later run sends the "
                    f"digest, and from {due:%d %b %H:%M} WIB it is an alert"
                ),
            )
        raise SignalsFailed(freshness.note)
    if not data.snapshot_ends:
        raise SignalsFailed("no snapshot: run idx signals-snapshot")

    first_snapshot = data.snapshot_ends[0]
    last_sent = max(data.sent_days, default=None)
    pending = pending_days(data.trading_days, first_snapshot, data.sent_days)
    # Closed today is only quiet when nothing is waiting: Friday's run can
    # start on Saturday, and Friday's digest must still go out.
    if not pending and freshness.status in ("weekend", "holiday"):
        return RunSummary(status="quiet", note=freshness.note)

    rules = Rules.load()
    decisions = data.decisions
    digested = set(data.sent_days)
    since = last_sent
    summary = RunSummary(status="sent" if send else "printed")

    for day in pending:
        prices_d = cut(data.prices, day)
        # Only what was known on day d: snapshots made before it.
        snapshots_d = data.snapshots[data.snapshots["data_end"] < day]
        ends_d = [end for end in data.snapshot_ends if end < day]
        positions = replay(
            prices_d,
            snapshots_d,
            decisions,
            digested,
            delisted_as_of(prices_d, data.delisted, day),
            rules,
            day,
            snapshot_ends=ends_d,
        )
        # Older than the newest trading day: this run is catching up, so the
        # next open (when the entry was meant to be bought) has passed. For
        # the newest day it has passed only if the run started very late.
        late = day < latest
        open_passed = late or (now is not None and next_open_passed(day, now, holidays))
        messages = build_digest(
            day,
            positions,
            prices_d,
            since=since,
            snapshot_date=ends_d[-1],
            late=late,
            entry_open_passed=open_passed,
            dashboard_url=dashboard_url,
        )
        announced = decisions_for_day(positions, day)

        if send:
            sender(messages)  # a TelegramError stops here: nothing is logged
            con = con_factory()
            try:
                # The unsplit text: split_messages gives the same parts back
                # on --resend.
                store.record_digest(
                    con, day, announced, "\n".join(messages), len(messages), late
                )
            finally:
                con.close()
            # The next day's replay must treat this day as sent: its flags
            # now come from the log, like any other digested day.
            if not announced.empty:  # concat with an empty frame warns in pandas
                decisions = pd.concat(
                    [decisions, announced.assign(logged_at=pd.Timestamp.now())],
                    ignore_index=True,
                )
            digested.add(day)
            summary.digests_sent += 1
        else:
            print(PREVIEW_RULE)
            for message in messages:
                print(message)
            summary.digests_printed += 1

        summary.new_entries += int((announced["kind"] == "entry").sum())
        # Counted from the positions, not the log: time stops are not logged.
        summary.exits += exits_signalled_on(positions, day)
        since = day

    if not pending:
        summary.status = "already_sent"
        if last_sent is None:
            # The first evening after a snapshot: its first day is still ahead.
            summary.note = "first digest comes after the next trading day"
        else:
            summary.note = f"the digest for {last_sent} was already sent"

    # Rebuilt even when nothing was pending: a previous run may have sent its
    # digests and then failed before this point.
    positions = replay(
        data.prices,
        data.snapshots,
        decisions,
        digested,
        delisted_as_of(data.prices, data.delisted, latest),
        rules,
        latest,
        snapshot_ends=data.snapshot_ends,
    )
    con = con_factory()
    try:
        store.write_positions(con, positions, POSITION_TYPES)
    finally:
        con.close()  # dbt opens the same database next
    if not dbt(["build", "--select", "tag:signals"], target):
        raise SignalsFailed("dbt build of the signals mart failed: see dbt output")

    summary.open_positions = int(
        positions["status"].isin(["open", "exit_signalled"]).sum()
    )
    summary.vanished = _vanished(decisions, positions)
    return summary


def resend_digest(
    con_factory: Callable[[], duckdb.DuckDBPyConnection],
    day: date,
    sender: Callable[[list[str]], int],
) -> int:
    """Send the logged digest for `day` again, exactly as stored.

    Nothing is recomputed and nothing is logged: the decisions of that day
    stay as they were.
    """
    con = con_factory()
    try:
        store.ensure_tables(con)
        row = con.execute(
            f"SELECT text FROM {store.SCHEMA}.digests WHERE trading_date = ?"
            " ORDER BY sent_at DESC LIMIT 1",
            [day],
        ).fetchone()
    finally:
        con.close()
    if row is None:
        raise SignalsFailed(f"no digest logged for {day}")
    messages = split_messages(row[0])
    sender(messages)
    return len(messages)


def summary_line(summary: RunSummary) -> str:
    """The public one-liner for stdout and the Actions summary (counts only)."""
    if summary.status in ("quiet", "already_sent"):
        return f"Signals: no digest tonight ({summary.note})."
    if summary.status == "waiting":
        return f"Signals: no digest yet ({summary.note})."
    if summary.status == "sent":
        line = f"Signals: {_digests(summary.digests_sent)} sent"
    else:
        line = f"Signals: {_digests(summary.digests_printed)} printed (not sent)"
    line += (
        f", {summary.new_entries} new entries, {summary.exits} exits, "
        f"{summary.open_positions} open positions."
    )
    if summary.vanished:
        line += (
            f" WARNING: {summary.vanished} announced entries missing from the "
            "replay (data changed?)."
        )
    return line


# --- helpers ----------------------------------------------------------------


def _digests(count: int) -> str:
    return f"{count} digest" if count == 1 else f"{count} digests"


def pending_days(
    trading_days: list[date], first_snapshot: date, done: set[date]
) -> list[date]:
    """Trading days after the first snapshot and after the last day done."""
    last = max(done, default=first_snapshot)
    return [d for d in trading_days if d > first_snapshot and d > last]


def read_inputs(con_factory, today: date, *, trial: bool = False) -> Inputs:
    """Read prices and the signals log; data after `today` is left out.

    `today` is the evening the run works for, as in run_signals. With `trial`,
    the log of the rules on trial is read instead of the live one.
    """
    con = con_factory()
    try:
        store.ensure_tables(con)  # a first run may find no signals tables yet
        prices = load_prices(con)
        ihsg = load_ihsg(con)
        companies = load_companies(con)
        snapshots = store.read_snapshots(con, trial=trial)
        snapshot_runs = store.read_snapshot_runs(con, trial=trial)
        decisions = store.read_decisions(con, trial=trial)
        done = store.read_trial_days(con) if trial else store.read_digests(con)
    finally:
        con.close()

    # astype(object): with no rows at all (no pair or rule ever qualified), map()
    # keeps the timestamp type, which cannot be compared with a date.
    data_ends = snapshots["data_end"].map(as_date).astype(object)
    snapshots = snapshots.assign(data_end=data_ends)
    return Inputs(
        prices=cut(prices, today),
        trading_days=sorted(d for d in ihsg["date"] if d <= today),
        delisted=set(companies.loc[companies["is_delisted"], "ticker"]),
        snapshots=snapshots,
        snapshot_ends=[as_date(d) for d in snapshot_runs["data_end"]],
        decisions=decisions,
        sent_days={as_date(d) for d in done["trading_date"]},
    )


def cut(prices: dict[str, pd.DataFrame], day: date) -> dict[str, pd.DataFrame]:
    """Each frame's rows up to and including `day`; tickers with none dropped."""
    out = {}
    for ticker, frame in prices.items():
        kept = frame[frame["date"] <= day]
        if not kept.empty:
            out[ticker] = kept.reset_index(drop=True)
    return out


def delisted_as_of(
    prices: dict[str, pd.DataFrame], delisted: set[str], day: date
) -> set[str]:
    """The delisted tickers that had already stopped trading by `day`.

    dim_company says who is delisted *today*. Replaying as of an earlier day
    d, a stock that still has a price row on d was not delisted yet; calling
    it delisted would force-close its position at d's close, an exit that
    never happened. (A ticker with no rows at all up to d is not in `prices`
    and is not replayed anyway.)
    """
    return {
        ticker
        for ticker in delisted
        if ticker in prices and prices[ticker]["date"].iloc[-1] < day
    }


def _vanished(decisions: pd.DataFrame, positions: pd.DataFrame) -> int:
    """Logged entries whose signal has no row in the replay.

    Frozen decisions should make this impossible; if it happens, a sent
    digest no longer matches the record, and the summary says so.
    """
    entries = decisions[decisions["kind"] == "entry"]
    ids = {
        f"{e.strategy}|{e.ticker}|{as_date(e.trading_date):%Y-%m-%d}"
        for e in entries.itertuples()
    }
    return len(ids - set(positions["signal_id"]))
