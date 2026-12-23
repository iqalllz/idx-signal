"""Daily prices and corporate actions from Yahoo Finance (yfinance).

yfinance returns one wide frame per batch. We reshape it into long, per-ticker
tables and store each ticker as its own raw Parquet file, so a crashed run can
resume by skipping files that already exist.
"""

import time
from dataclasses import dataclass, field
from datetime import date, timedelta

import pandas as pd
import yfinance as yf

from idx_signal import config, storage

IHSG_SYMBOL = "^JKSE"
IHSG_TICKER = "IHSG"

# A loaded close this far from what Yahoo says now was restated, not rounded.
RESTATED_TOLERANCE = 0.005
PRICE_COLUMNS = [
    "ticker",
    "date",
    "open",
    "high",
    "low",
    "close",
    "adj_close",
    "volume",
]
ACTION_COLUMNS = ["ticker", "date", "dividend", "split_ratio"]
# Added when a batch is written, not by reshape_download: the reshaped frames
# stay "what Yahoo returned"; load_kind describes the load, not the data.
LOAD_KIND_FULL = "full"
LOAD_KIND_DAILY = "daily"
# How far back each daily run looks. Wider than a long weekend plus a missed
# run, so a skipped day is filled in by the next run's overlap.
DAILY_WINDOW_DAYS = 10
# If this share of the expected tickers has no row on a trading day, we assume
# Yahoo is blocking or failing us rather than 50%+ of IDX being suspended.
BLOCKED_SHARE = 0.5

_PRICE_FIELDS = {
    "Open": "open",
    "High": "high",
    "Low": "low",
    "Close": "close",
    "Adj Close": "adj_close",
    "Volume": "volume",
}
_BACKOFF_START_S = 2


def to_yf_symbol(ticker: str) -> str:
    """IDX tickers trade on Yahoo with a '.JK' suffix (BBCA -> BBCA.JK)."""
    return f"{ticker}.JK"


def _symbol_frame(
    raw: pd.DataFrame, symbol: str, symbol_to_ticker: dict
) -> pd.DataFrame:
    """Slice one symbol's columns out of the wide frame, or an empty frame."""
    if isinstance(raw.columns, pd.MultiIndex):
        if symbol not in raw.columns.get_level_values(0):
            return pd.DataFrame()
        return raw[symbol]
    # Defensive: a flat frame (just field columns) only makes sense for a
    # single requested symbol.
    return raw if len(symbol_to_ticker) == 1 else pd.DataFrame()


def _one_ticker(sub: pd.DataFrame, ticker: str) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Turn one symbol's wide slice into (prices, actions) frames."""
    empty_prices = pd.DataFrame(columns=PRICE_COLUMNS)
    empty_actions = pd.DataFrame(columns=ACTION_COLUMNS)
    if sub.empty:
        return empty_prices, empty_actions

    sub = sub.copy()
    # The index is midnight Asia/Jakarta. Taking .date on it as-is keeps the
    # Jakarta calendar day; converting to UTC first would shift it back a day.
    sub["date"] = sub.index.date

    ohlc = ["Open", "High", "Low", "Close"]
    priced = sub.dropna(subset=ohlc, how="all")
    if priced.empty:
        return empty_prices, empty_actions

    out = priced.rename(columns=_PRICE_FIELDS)
    out["ticker"] = ticker
    out = out[PRICE_COLUMNS].reset_index(drop=True)

    dividend = priced.get("Dividends", pd.Series(0.0, index=priced.index)).fillna(0.0)
    split = priced.get("Stock Splits", pd.Series(0.0, index=priced.index)).fillna(0.0)
    has_action = (dividend != 0) | (split != 0)
    actions = pd.DataFrame(
        {
            "ticker": ticker,
            "date": priced["date"],
            "dividend": dividend,
            "split_ratio": split,
        }
    )[has_action].reset_index(drop=True)
    return out, actions


def reshape_download(
    raw: pd.DataFrame, symbol_to_ticker: dict[str, str]
) -> tuple[pd.DataFrame, pd.DataFrame, list[str]]:
    """Reshape a yfinance batch into long prices, long actions, empty tickers.

    Symbols with no usable OHLC rows (delisted, unknown) come back from
    yfinance as all-NaN columns or not at all; we report them as empty rather
    than writing rows of NaN.
    """
    price_parts, action_parts, empty = [], [], []
    for symbol, ticker in symbol_to_ticker.items():
        sub = _symbol_frame(raw, symbol, symbol_to_ticker)
        p, a = _one_ticker(sub, ticker)
        if p.empty:
            empty.append(ticker)
            continue
        price_parts.append(p)
        action_parts.append(a)

    prices = (
        pd.concat(price_parts, ignore_index=True)
        if price_parts
        else pd.DataFrame(columns=PRICE_COLUMNS)
    )
    actions = (
        pd.concat(action_parts, ignore_index=True)
        if action_parts
        else pd.DataFrame(columns=ACTION_COLUMNS)
    )
    return prices, actions, empty


def _download_with_retry(download, symbols, start, end, sleep):
    """Call download, retrying with 2/4/8 s backoff; re-raise when exhausted.

    Re-raising (instead of skipping) keeps failures loud; because finished
    tickers are skipped on rerun, simply running again resumes the work.
    """
    wait = _BACKOFF_START_S
    for attempt in range(config.MAX_RETRIES + 1):
        try:
            return download(
                symbols,
                start=start,
                end=end + timedelta(days=1),  # yfinance's end is exclusive
                group_by="ticker",
                auto_adjust=False,
                actions=True,
                threads=True,
                progress=False,
            )
        except Exception:
            if attempt == config.MAX_RETRIES:
                raise
            sleep(wait)
            wait *= 2


def _write_batch(raw, mapping, partition) -> list[str]:
    """Write each non-empty ticker's files; return the empty tickers.

    Per ticker the actions file goes first and the prices file last. Resume
    skips a ticker once its prices file exists, so prices must be the "ticker
    complete" marker: a crash in between leaves no prices file and the rerun
    redoes the ticker instead of silently losing its actions.
    """
    prices, actions, empty = reshape_download(raw, mapping)
    # Every backfill download is a whole history ("full"). staging uses this to
    # tell it apart from small incremental "daily" loads (see stg_prices.sql).
    prices["load_kind"] = LOAD_KIND_FULL
    actions["load_kind"] = LOAD_KIND_FULL
    actions_by_ticker = dict(tuple(actions.groupby("ticker")))
    for ticker, frame in prices.groupby("ticker"):
        if ticker in actions_by_ticker:
            storage.write_raw(actions_by_ticker[ticker], "actions", partition, ticker)
        storage.write_raw(frame, "prices", partition, ticker)
    return empty


def _download_batches(download, mapping, start, end, sleep):
    """Yield (raw, batch_mapping) per polite batch of symbols, pausing between.

    Shared by the backfill and the daily update so both obey the same batch
    size, pause and retry rules.
    """
    items = list(mapping.items())
    size = config.YF_BATCH_SIZE
    for n, i in enumerate(range(0, len(items), size)):
        if n > 0:
            sleep(config.YF_BATCH_PAUSE_S)
        batch = dict(items[i : i + size])
        yield _download_with_retry(download, list(batch), start, end, sleep), batch


def backfill_prices(
    tickers: list[str],
    start: date,
    end: date,
    load_date: date,
    *,
    download=yf.download,
    sleep=time.sleep,
) -> list[str]:
    """Download prices and actions for tickers plus IHSG; return empty tickers.

    Tickers already written for this load_date are skipped so the job can be
    rerun after a failure. Empty tickers get no file, so they are retried on
    rerun; that is cheap and they are expected for delisted names.
    """
    partition = f"load_date={load_date}"
    mapping = {to_yf_symbol(t): t for t in tickers}
    mapping[IHSG_SYMBOL] = IHSG_TICKER
    todo = [
        (sym, t)
        for sym, t in mapping.items()
        if not storage.raw_exists("prices", partition, t)
    ]

    empty_all: list[str] = []
    for raw, batch in _download_batches(download, dict(todo), start, end, sleep):
        empty_all.extend(_write_batch(raw, batch, partition))
    return empty_all


class FetchLooksBlocked(RuntimeError):
    """Raised when a trading day's fetch is missing too many tickers."""


@dataclass
class UpdateResult:
    """What one daily update did (the job logs it and decides what to load).

    latest_day is the newest trading day loaded (None when nothing was).
    waiting_day is a newer day held back because waiting_stocks stocks have
    no close yet (None when nothing waits); a later run loads it.
    rows_written counts daily window rows only; full-history reloads are listed
    in full_tickers instead of being counted row by row.
    """

    no_new_data: bool
    daily_tickers: list[str] = field(default_factory=list)
    full_tickers: list[str] = field(default_factory=list)
    empty_tickers: list[str] = field(default_factory=list)
    rows_written: int = 0
    latest_day: date | None = None
    waiting_day: date | None = None
    waiting_stocks: int = 0


def _is_padded_row(ihsg: pd.DataFrame, day: date) -> bool:
    """True if IHSG's row for `day` is Yahoo padding, not a real session.

    On some holidays Yahoo repeats the previous close with zero volume instead
    of omitting the day.
    """
    rows = ihsg.reset_index(drop=True)
    idx = rows.index[rows["date"] == day]
    if len(idx) == 0 or idx[0] == 0:
        return False
    row, prev = rows.loc[idx[0]], rows.loc[idx[0] - 1]
    return row["volume"] == 0 and row["close"] == prev["close"]


def _days_without_stock_close(window: pd.DataFrame) -> dict[date, int]:
    """Days on which some stocks have a row but no close yet, with how many.

    In the small hours after a trading day Yahoo can serve the day's open,
    high, low and volume without the close, for nearly every stock (831 to
    834 of them on 16, 17 and 21 Dec 2026). An hour or two later it is
    complete. The index is left out: see _newest_trading_day.
    """
    rows = window[(window["ticker"] != IHSG_TICKER) & window["close"].isna()]
    return {day: int(n) for day, n in rows.groupby("date").size().items()}


def _newest_trading_day(
    window: pd.DataFrame, unfinished: set[date] = frozenset()
) -> date | None:
    """The newest finished day IDX really traded, skipping padded holiday rows.

    The morning after a trading day Yahoo can have the index's open, high and
    low but no close yet, while every stock is complete (seen for 2026-12-09).
    That is a real day as long as stocks traded. Its missing close is loaded
    as it is; the next runs fetch the same days again and fill it in.

    A stock without a close is different: staging needs one for every stock,
    so `unfinished` days (some stock has no close yet) are not picked.
    """
    is_index = window["ticker"] == IHSG_TICKER
    ihsg = window[is_index].sort_values("date")
    days_stocks_traded = set(window.loc[~is_index & (window["volume"] > 0), "date"])
    real_days = [
        day
        for day, close in zip(ihsg["date"], ihsg["close"], strict=True)
        if not _is_padded_row(ihsg, day)
        and day not in unfinished
        and (pd.notna(close) or day in days_stocks_traded)
    ]
    return max(real_days, default=None)


def _restated_tickers(window: pd.DataFrame, loaded: pd.DataFrame | None) -> set[str]:
    """Stocks whose close Yahoo has changed since we loaded it.

    A rights issue scales a stock's earlier prices without a recorded action, so
    this is the only sign of it. Without a new full history, our old rows and the
    new ones would sit on different bases and look like a crash.
    """
    if loaded is None or loaded.empty:
        return set()
    both = window.merge(loaded, on=["ticker", "date"], suffixes=("", "_loaded"))
    both = both[both["ticker"] != IHSG_TICKER]
    # A missing close on either side compares as False.
    changed = (both["close"] / both["close_loaded"] - 1).abs() > RESTATED_TOLERANCE
    return set(both.loc[changed, "ticker"])


def update_prices(
    tickers: list[str],
    last_day: date,
    load_date: date,
    *,
    since: date | None = None,
    needs_full: set[str] | None = None,
    expected_active: set[str] | None = None,
    loaded_closes: pd.DataFrame | None = None,
    download=yf.download,
    sleep=time.sleep,
) -> UpdateResult:
    """Fetch the last few days for every ticker; fully reload any with actions.

    `last_day` is the last day that can have end-of-day prices
    (config.last_evening_jakarta), so a run that starts after midnight asks
    for yesterday. If that day has no prices (a holiday), trading days before
    it that were never loaded are still loaded.

    Why full reloads: Yahoo restates a ticker's whole adjusted history when a
    dividend or split happens, so a few new daily rows would sit next to stale
    adj_close values. Re-downloading the full history for just those tickers
    fixes that cheaply (staging keeps the newest full load, then newer dailies).

    Why `since`: staging stitches daily rows onto the ticker's last loaded day,
    so the window must reach back to it. After an outage longer than
    DAILY_WINDOW_DAYS the caller passes the latest loaded date and the window
    widens to start the day after it.

    A ticker with an action is fully reloaded on every run while the action
    stays inside the window (about 8 trading days): intended, it is cheap and
    keeps the newest full load correct.

    `needs_full`: tickers that have no prior full prices load (new listings, or
    first run). The caller computes them; they get a full history even without
    a window action, otherwise they would only ever have daily rows.

    `loaded_closes`: the recent closes already held (ticker, date, close). A stock
    whose close Yahoo has changed since is fully reloaded, see _restated_tickers.

    A ticker gets one file per load_date: its full history or its window rows.
    Nothing is written when there is no trading day newer than `since`, or
    when the fetch looks blocked.
    """
    partition = f"load_date={load_date}"
    start = last_day - timedelta(days=DAILY_WINDOW_DAYS)
    if since is not None:
        start = min(start, since + timedelta(days=1))
    mapping = {to_yf_symbol(t): t for t in tickers}
    mapping[IHSG_SYMBOL] = IHSG_TICKER

    price_parts, action_parts, empty = [], [], []
    for raw, batch in _download_batches(download, mapping, start, last_day, sleep):
        p, a, e = reshape_download(raw, batch)
        price_parts.append(p)
        action_parts.append(a)
        empty.extend(e)
    window = pd.concat(price_parts, ignore_index=True)
    window_actions = pd.concat(action_parts, ignore_index=True)

    # A holiday still leaves earlier trading days in the window. If IHSG has no
    # row anywhere in it, Yahoo returned nothing (rate limit or block, which
    # yf.download usually reports as empty data, not an exception), so fail
    # loudly instead of reporting a quiet "holiday".
    if IHSG_TICKER not in set(window["ticker"]):
        what = "no rows at all" if window.empty else "no IHSG rows"
        raise FetchLooksBlocked(
            f"Yahoo returned {what} for {start} to {last_day}; a holiday would "
            "still leave earlier trading days, so the fetch looks blocked"
        )

    # IHSG trades every IDX trading day, so its newest real row is the newest
    # trading day. Normally that is last_day. If last_day was a holiday or a
    # weekend it is an earlier day: already loaded (nothing to do, not an
    # error), or missed by an earlier run (load it now).
    # A newer day whose stocks still lack closes is held back, not loaded: a
    # later run fetches it again once Yahoo has finished it. Older complete
    # days an earlier run missed are still loaded now.
    unfinished = _days_without_stock_close(window)
    newest = _newest_trading_day(window, set(unfinished))
    held_back = [day for day in unfinished if newest is None or day > newest]
    waiting_day = max(held_back, default=None)
    waiting = {
        "waiting_day": waiting_day,
        "waiting_stocks": unfinished[waiting_day] if waiting_day else 0,
    }
    if newest is None or (since is not None and newest <= since):
        return UpdateResult(no_new_data=True, empty_tickers=empty, **waiting)
    # Drop anything after it: a padded holiday row would otherwise be loaded
    # and look like a trading day. The actions are not cut: a split dated
    # after `newest` means Yahoo already restated the older prices.
    window = window[window["date"] <= newest]
    newest_rows = window[window["date"] == newest]

    if expected_active:
        # Only count tickers we actually asked for.
        expected = expected_active & set(tickers)
        missing = expected - set(newest_rows["ticker"])
        if expected and len(missing) >= BLOCKED_SHARE * len(expected):
            raise FetchLooksBlocked(
                f"{len(missing)} of {len(expected)} expected tickers "
                f"have no row for {newest} although IHSG does"
            )

    with_action = set(
        window_actions.loc[
            (window_actions["dividend"] != 0) | (window_actions["split_ratio"] != 0),
            "ticker",
        ]
    )
    restated = _restated_tickers(window, loaded_closes)
    full = sorted(with_action | restated | ((needs_full or set()) & set(tickers)))
    result = UpdateResult(
        no_new_data=False,
        full_tickers=full,
        empty_tickers=empty,
        latest_day=newest,
        **waiting,
    )

    if full:
        sleep(config.YF_BATCH_PAUSE_S)
        full_map = {s: t for s, t in mapping.items() if t in full}
        for raw, batch in _download_batches(
            download, full_map, config.BACKFILL_START, newest, sleep
        ):
            # _write_batch writes actions first, prices last, as the backfill
            # does; the actions file is what keeps the ticker's history.
            empty_full = _write_batch(raw, batch, partition)
            # Nothing came back for the full history: keep the window rows
            # as a daily load instead of losing them.
            for ticker in empty_full:
                full.remove(ticker)
                result.empty_tickers.append(ticker)

    # Daily rows for everyone else. Their window has no actions by definition
    # (any action sends a ticker to the full path), so no actions file; we
    # delete one left by an earlier same-day run that had loaded it in full.
    daily = window[~window["ticker"].isin(full)].copy()
    daily["load_kind"] = LOAD_KIND_DAILY
    for ticker, frame in daily.groupby("ticker"):
        storage.remove_raw("actions", partition, ticker)
        storage.write_raw(frame, "prices", partition, ticker)
        result.daily_tickers.append(ticker)
    result.rows_written += len(daily)
    return result
