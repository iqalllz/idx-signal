"""Replay: run every qualified strategy x stock pair through the engine, live.

Each evening the signal job rebuilds the whole live record from scratch: for
every snapshot (oldest first) and every pair in it, compute the strategy's
flags, keep only the entries that snapshot is responsible for, and let the
phase 4 engine decide fills, exits and returns. So the live results follow
exactly the rules that were backtested; nothing here decides a fill.

Three things make a replay honest about the past:
- Windows. A signal on day t belongs to the latest snapshot with
  data_end < t, so each snapshot only gets the entries in its own window.
  Exits are never masked: a position exits under the rule (and time stop) of
  the snapshot that opened it, even after a newer snapshot changed the
  parameters or dropped the pair.
- One position per pair across snapshots. A newer snapshot cannot enter while
  an older snapshot's position is still held.
- Frozen decisions. On days whose digest was already sent, entry and exit
  flags come from the decisions log, never recomputed: adjusted prices get
  rewritten after dividends, and a sent digest must stay true. Only rule
  exits are logged: a time stop counts rows, which price rewrites cannot
  move, so the engine re-derives it (a logged flag would win over it in the
  engine and relabel the exit "signal").

Liquidity is estimated at the signal day's close (the next open is unknown
when the digest goes out). On days not yet digested, an entry whose estimate
fails is recorded as not filled and is never handed to the engine.
"""

import json
from datetime import date

import numpy as np
import pandas as pd

from idx_signal.backtest.engine import SkipEvent, Trade, simulate, size_position
from idx_signal.backtest.rules import Rules
from idx_signal.backtest.strategies import STRATEGIES
from idx_signal.backtest.walkforward import as_date, ensure_python_dates

POSITION_COLUMNS = [
    "signal_id",
    "strategy",
    "ticker",
    "params_key",
    "params_json",  # the parameters themselves, e.g. for the digest's exit rule
    "snapshot_data_end",
    "signal_date",
    "status",
    "not_filled_reason",
    "entry_date",
    "entry_price",
    "shares",
    "exit_signal_date",
    "exit_reason",
    "exit_date",
    "exit_price",
    "net_return",
    "holding_days",
    "est_adv_share",
    "liquidity_label",
    "oos_trades",
    "win_rate",
    "mean_net",
]

# SQL type of each position column, for signals.positions. Needed because a
# column that is NULL in every row (say entry_date, on an evening where no
# entry has filled yet) has no type pandas can pass on, and DuckDB would guess
# one that fct_signal cannot compare with a date.
POSITION_TYPES = {
    "signal_id": "VARCHAR",
    "strategy": "VARCHAR",
    "ticker": "VARCHAR",
    "params_key": "VARCHAR",
    "params_json": "VARCHAR",
    "snapshot_data_end": "DATE",
    "signal_date": "DATE",
    "status": "VARCHAR",
    "not_filled_reason": "VARCHAR",
    "entry_date": "DATE",
    "entry_price": "DOUBLE",
    "shares": "BIGINT",
    "exit_signal_date": "DATE",
    "exit_reason": "VARCHAR",
    "exit_date": "DATE",
    "exit_price": "DOUBLE",
    "net_return": "DOUBLE",
    "holding_days": "INTEGER",
    "est_adv_share": "DOUBLE",
    "liquidity_label": "VARCHAR",
    "oos_trades": "INTEGER",
    "win_rate": "DOUBLE",
    "mean_net": "DOUBLE",
}

# Estimated position / adv20 below this is "deep"; up to the engine's 5% cap
# it is "thin" (above the cap the entry is not sent at all).
DEEP_ADV_SHARE = 0.01

# Engine exit_reason of an unfinished live position -> status.
UNFINISHED_STATUS = {"open": "open", "exit_pending": "exit_signalled"}


def replay(
    prices: dict[str, pd.DataFrame],
    snapshots: pd.DataFrame,
    decisions: pd.DataFrame,
    digested: set[date],
    delisted: set[str],
    rules: Rules,
    data_end: date,
    *,
    snapshot_ends: list[date] | None = None,
) -> pd.DataFrame:
    """One row per entry signal of every snapshot pair (see POSITION_COLUMNS).

    `prices` may be cut at an earlier day by the caller (catch-up replays "as
    of" day d); `data_end` is then that day. `digested` holds the trading days
    whose digest was sent; their flags come from `decisions`.
    `snapshot_ends` is the data_end of every snapshot run, empty ones
    included (signals.snapshot_runs); default: the data_ends in `snapshots`.
    """
    if snapshots.empty:
        return pd.DataFrame(columns=POSITION_COLUMNS)
    prices = ensure_python_dates(prices)
    snapshots = snapshots.assign(data_end=snapshots["data_end"].map(as_date))

    # A snapshot's window ends where the next snapshot run begins, whatever
    # pairs that run holds: a pair dropped by a newer snapshot gets no new
    # entries, and a newer snapshot with no pairs at all stops every entry.
    # (The union also keeps every snapshot row's own data_end in the list.)
    ends = sorted(
        set(snapshots["data_end"]) | {as_date(d) for d in snapshot_ends or []}
    )
    next_end = dict(zip(ends, [*ends[1:], None], strict=True))
    logged = _logged_days(decisions)

    rows: list[dict] = []
    ordered = snapshots.sort_values("data_end", kind="stable")
    for (strategy, ticker), pair in ordered.groupby(["strategy", "ticker"]):
        if ticker not in prices:
            continue  # no price history (e.g. not loaded): nothing to replay
        rows += _replay_pair(
            prices[ticker],
            pair,
            strategy,
            ticker,
            next_end,
            logged,
            digested,
            ticker in delisted,
            rules,
            data_end,
        )

    out = pd.DataFrame(rows, columns=POSITION_COLUMNS)
    return out.sort_values(["signal_date", "strategy", "ticker"]).reset_index(drop=True)


def _logged_days(decisions: pd.DataFrame) -> dict[tuple[str, str, str], set[date]]:
    """(strategy, ticker, kind) -> the days a sent digest announced that kind."""
    logged: dict[tuple[str, str, str], set[date]] = {}
    for d in decisions.itertuples():
        key = (d.strategy, d.ticker, d.kind)
        logged.setdefault(key, set()).add(as_date(d.trading_date))
    return logged


def _replay_pair(
    frame: pd.DataFrame,
    pair: pd.DataFrame,
    strategy: str,
    ticker: str,
    next_end: dict[date, date | None],
    logged: dict[tuple[str, str, str], set[date]],
    digested: set[date],
    delisted: bool,
    rules: Rules,
    data_end: date,
) -> list[dict]:
    """All rows of one strategy x stock pair, snapshot by snapshot (oldest first)."""
    n = len(frame)
    dates = frame["date"].to_numpy()
    row_of = {d: i for i, d in enumerate(dates)}
    is_digested = _on_days(dates, digested)
    logged_entry = _on_days(dates, logged.get((strategy, ticker, "entry"), set()))
    logged_exit = _on_days(dates, logged.get((strategy, ticker, "exit"), set()))
    estimates = [
        _estimate(c, a)
        for c, a in zip(frame["close_traded"], frame["adv20"], strict=True)
    ]
    estimate_ok = np.array([reason is None for _, reason in estimates], dtype=bool)

    def row(snap, signal_date, **fields):
        """An output row for `snap`, carrying the estimate of the signal day."""
        share, failed = estimates[row_of[signal_date]]
        # A failed estimate gets no label, even on a logged (sent) entry.
        label = None if failed else _liquidity_label(share)
        return _row(snap, strategy, ticker, signal_date, share, label, fields)

    rows: list[dict] = []
    blocked_until = 0  # entries before this row are masked (earlier position)
    for snap in pair.itertuples():
        strat = STRATEGIES[strategy](**json.loads(snap.params_json))
        entries, exits = strat.signals(frame)
        entries, exits = _frozen_flags(
            entries, exits, is_digested, logged_entry, logged_exit
        )
        wanted = (
            entries
            & _window(dates, snap.data_end, next_end[snap.data_end])
            & (np.arange(n) >= blocked_until)
        )
        # Logged entries were sent: the estimate does not judge them again.
        fillable = wanted & (is_digested | estimate_ok)

        events: list[SkipEvent] = []
        trades, _ = simulate(
            frame,
            fillable,
            exits,
            rules,
            time_stop=strat.time_stop(),
            ticker=ticker,
            data_end=data_end,
            live=True,
            delisted=delisted,
            events=events,
        )

        for t in trades:
            rows.append(row(snap, t.entry_signal_date, **_trade_fields(t)))
        for e in events:
            if e.reason == "pending":
                rows.append(row(snap, e.signal_date, status="signalled"))
            else:
                rows.append(
                    row(
                        snap,
                        e.signal_date,
                        status="not_filled",
                        not_filled_reason=e.reason,
                    )
                )
        # Not sent: estimate failed. Only signals the engine would actually
        # have looked at (not ones while a position was held) get a row.
        not_sent = wanted & ~fillable & ~_held(trades, n)
        for i in np.flatnonzero(not_sent):
            rows.append(
                row(
                    snap,
                    dates[i],
                    status="not_filled",
                    not_filled_reason=estimates[i][1],
                )
            )

        if trades:
            last = trades[-1]
            # Closed: a later snapshot may enter from the exit row's close on
            # (as the engine does). Still held: it blocks everything after.
            blocked_until = n if last.exit_idx is None else last.exit_idx
            if last.exit_reason == "forced_exit":
                blocked_until = n  # the stock never trades again (as in _held)
    return rows


def _on_days(dates: np.ndarray, days: set[date]) -> np.ndarray:
    """Boolean array: True on the rows whose date is in `days`."""
    return np.array([d in days for d in dates], dtype=bool)


def _window(dates: np.ndarray, start: date, end: date | None) -> np.ndarray:
    """Signal days a snapshot owns: after its data_end, up to the next one's."""
    after = np.array([d > start for d in dates], dtype=bool)
    if end is None:
        return after  # the newest snapshot: no upper bound
    return after & np.array([d <= end for d in dates], dtype=bool)


def _frozen_flags(
    entries: np.ndarray,
    exits: np.ndarray,
    is_digested: np.ndarray,
    logged_entry: np.ndarray,
    logged_exit: np.ndarray,
) -> tuple[np.ndarray, np.ndarray]:
    """Computed flags, except on digested days, where the log decides.

    A digested day without a logged entry has no entry, whatever the
    indicator says today (and likewise for exits).
    """
    entries = np.where(is_digested, logged_entry, np.asarray(entries, dtype=bool))
    exits = np.where(is_digested, logged_exit, np.asarray(exits, dtype=bool))
    return entries, exits


def _estimate(close: float, adv20: float) -> tuple[float, str | None]:
    """Estimated position / adv20 at the signal close, and why it fails (or None).

    The engine sizes with the next open, unknown when the digest goes out, so
    this uses the same sizing rule (size_position) on the signal day's close.
    """
    if not np.isfinite(close) or close <= 0:
        return np.nan, "liquidity_estimate"  # no price to size with
    # Infinite adv20 switches the liquidity cap off: lots only.
    shares, _ = size_position(close, np.inf)
    if shares == 0:
        return np.nan, "zero_lots_estimate"
    share = shares * close / adv20 if np.isfinite(adv20) and adv20 > 0 else np.nan
    _, reason = size_position(close, adv20)
    return share, None if reason is None else f"{reason}_estimate"


def _held(trades: list[Trade], n: int) -> np.ndarray:
    """Rows where a new entry signal would be ignored: a position is held.

    Mirrors the engine: after a closed trade the next entry may be decided on
    the exit row; an unfinished or forced-out position blocks the rest.
    """
    held = np.zeros(n, dtype=bool)
    for t in trades:
        signal_row = t.entry_idx - 1
        if t.exit_idx is None or t.exit_reason == "forced_exit":
            held[signal_row + 1 :] = True
        else:
            held[signal_row + 1 : t.exit_idx] = True
    return held


def _trade_fields(t: Trade) -> dict:
    """Columns that come from an engine trade (finished or not)."""
    if t.exit_reason == "exit_pending":
        # exit_signalled: why the sell was decided ("signal" or "time_stop").
        # The digest logs only rule exits; time stops are not frozen.
        exit_reason = t.pending_reason
    elif t.exit_reason == "open":
        exit_reason = None  # still held: no exit decided yet
    else:
        exit_reason = t.exit_reason
    return {
        "status": UNFINISHED_STATUS.get(t.exit_reason, "closed"),
        "entry_date": t.entry_date,
        "entry_price": t.entry_price,
        "shares": t.shares,
        "exit_signal_date": t.exit_signal_date,
        "exit_reason": exit_reason,
        "exit_date": t.exit_date,
        "exit_price": t.exit_price,
        "net_return": t.net_return,
        "holding_days": t.holding_days,
    }


def _liquidity_label(share: float) -> str | None:
    if np.isnan(share):
        return None
    return "deep" if share < DEEP_ADV_SHARE else "thin"


def _row(
    snap, strategy: str, ticker: str, signal_date: date, share, label, fields
) -> dict:
    """One output row: identity, snapshot record, estimate, plus `fields`."""
    return {
        "signal_id": f"{strategy}|{ticker}|{signal_date:%Y-%m-%d}",
        "strategy": strategy,
        "ticker": ticker,
        "params_key": snap.params_key,
        "params_json": snap.params_json,
        "snapshot_data_end": snap.data_end,
        "signal_date": signal_date,
        "status": None,
        "not_filled_reason": None,
        "est_adv_share": share,
        "liquidity_label": label,
        "oos_trades": snap.oos_trades,
        "win_rate": snap.win_rate,
        "mean_net": snap.mean_net,
        **fields,
    }
