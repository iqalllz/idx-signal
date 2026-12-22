"""Rules on trial: followed every evening, never sent.

`idx trial` does for a rule that passed the backtest's gate what `idx signals`
does for the live pairs, minus the digest: it decides which signals the day
brought, freezes those decisions, and lets the replay (and so the engine) turn
them into positions. The result answers one question: does the rule still work
on days nobody had seen when it was chosen?

How it stays out of the way of the live signals:
- It reads and writes only the signals.trial_* tables (store.py, trial=True).
- It runs after the digest went out, as its own step in daily.yml.
- It knows no way to send: nothing here imports Telegram (a test checks it).

A day is logged once. After that its decisions come from the log, as for a sent
digest: adjusted prices get rewritten, and a record that changes afterwards
would prove nothing. Days missed by a late or skipped run are caught up, oldest
first. Days before the first trial snapshot are never added: they are already
in the backtest, and the rule was chosen knowing them.
"""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date

import duckdb
import pandas as pd

from idx_signal.backtest.rules import Rules
from idx_signal.signals import store
from idx_signal.signals.digest import decisions_for_day
from idx_signal.signals.replay import POSITION_TYPES, replay
from idx_signal.signals.run import (
    SignalsFailed,
    build_with_packages,
    cut,
    delisted_as_of,
    pending_days,
    read_inputs,
)


@dataclass
class TrialSummary:
    """What one run did, in counts only.

    status: "logged" (new days), "up_to_date" (nothing new) or "no_snapshot"
    (no backtest has written a trial snapshot yet).
    """

    status: str
    days_logged: int = 0
    new_entries: int = 0
    open_positions: int = 0


def run_trial(
    con_factory: Callable[[], duckdb.DuckDBPyConnection],
    *,
    today: date,
    target: str,
    dbt: Callable[[list[str], str], bool] | None = None,
) -> TrialSummary:
    """Log every pending day, rebuild the trial positions and their mart.

    `today` is the evening the run works for, as in run_signals.
    """
    data = read_inputs(con_factory, today, trial=True)
    if not data.snapshot_ends or not data.trading_days:
        return TrialSummary("no_snapshot")

    rules = Rules.load()
    decisions = data.decisions
    logged = set(data.sent_days)
    pending = pending_days(data.trading_days, data.snapshot_ends[0], logged)
    summary = TrialSummary("logged" if pending else "up_to_date")

    for day in pending:
        prices = cut(data.prices, day)
        positions = replay(
            prices,
            # Only what was known on that day: snapshots made before it.
            data.snapshots[data.snapshots["data_end"] < day],
            decisions,
            logged,
            delisted_as_of(prices, data.delisted, day),
            rules,
            day,
            snapshot_ends=[end for end in data.snapshot_ends if end < day],
        )
        new = decisions_for_day(positions, day)
        con = con_factory()
        try:
            store.record_trial_day(con, day, new)
        finally:
            con.close()
        if not new.empty:  # concat with an empty frame warns in pandas
            decisions = pd.concat(
                [decisions, new.assign(logged_at=pd.Timestamp.now())],
                ignore_index=True,
            )
        logged.add(day)
        summary.days_logged += 1
        summary.new_entries += int((new["kind"] == "entry").sum())

    # Rebuilt even when nothing was pending: an earlier run may have logged its
    # days and then failed before this point.
    latest = data.trading_days[-1]
    positions = replay(
        data.prices,
        data.snapshots,
        decisions,
        logged,
        delisted_as_of(data.prices, data.delisted, latest),
        rules,
        latest,
        snapshot_ends=data.snapshot_ends,
    )
    con = con_factory()
    try:
        store.write_positions(con, positions, POSITION_TYPES, trial=True)
    finally:
        con.close()  # dbt opens the same database next
    if not (dbt or build_with_packages)(["build", "--select", "tag:trial"], target):
        raise SignalsFailed("dbt build of the trial mart failed: see dbt output")

    summary.open_positions = int(
        positions["status"].isin(["open", "exit_signalled"]).sum()
    )
    return summary


def summary_line(summary: TrialSummary) -> str:
    """The public one-liner for stdout and the Actions summary (counts only)."""
    if summary.status == "no_snapshot":
        return "Trial: no snapshot yet, starts after the next backtest."
    held = _count(summary.open_positions, "open position", "open positions")
    if summary.status == "up_to_date":
        return f"Trial: up to date, {held}."
    days = _count(summary.days_logged, "day", "days")
    entries = _count(summary.new_entries, "new entry", "new entries")
    return f"Trial: {days} logged, {entries}, {held}."


def _count(n: int, one: str, many: str) -> str:
    return f"{n} {one if n == 1 else many}"
