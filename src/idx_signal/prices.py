"""Daily prices and corporate actions from Yahoo Finance (yfinance).

yfinance returns one wide frame per batch. We reshape it into long, per-ticker
tables and store each ticker as its own raw Parquet file, so a crashed run can
resume by skipping files that already exist.
"""

import time
from datetime import date, timedelta

import pandas as pd
import yfinance as yf

from idx_signal import config, storage

IHSG_SYMBOL = "^JKSE"
IHSG_TICKER = "IHSG"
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

    size = config.YF_BATCH_SIZE
    batches = [dict(todo[i : i + size]) for i in range(0, len(todo), size)]
    empty_all: list[str] = []
    for n, batch in enumerate(batches):
        if n > 0:
            sleep(config.YF_BATCH_PAUSE_S)
        raw = _download_with_retry(download, list(batch), start, end, sleep)
        empty_all.extend(_write_batch(raw, batch, partition))
    return empty_all
