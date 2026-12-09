"""Digest text: the daily Telegram message, built from the positions frame.

This module only builds text (and the decision rows to log); sending is a
separate step. Nothing here decides a fill or a return: it reads what the
replay (and so the engine) already produced.

Two kinds of rows are never shown: entries the liquidity estimate rejected
(`liquidity_estimate`, `zero_lots_estimate`). They were never sent, so they
must not show up in a later digest either.

Telegram HTML: every dynamic value goes through `html.escape`.
"""

import html
import json
import urllib.parse
from datetime import date, datetime

import pandas as pd

from idx_signal.backtest.strategies import STRATEGIES

DISCLAIMER = "Strategy output based on past data. Not investment advice."

# Reasons the engine gives for an entry that was signalled but not filled.
# The "_estimate" reasons are deliberately absent: those rows are not sent.
NOT_FILLED_TEXT = {
    "ara_no_fill": "limit up, no fill",
    "liquidity": "too illiquid at the open",
    "zero_lots": "less than one lot at the open",
    "no_trade_day": "no trading that day",
}

# Why an exit_signalled position will be sold, in the Exits section.
EXIT_REASON_TEXT = {"signal": "exit rule", "time_stop": "time stop"}

DECISION_COLUMNS = ["trading_date", "strategy", "ticker", "kind", "snapshot_data_end"]


def build_digest(
    day: date,
    positions: pd.DataFrame,
    prices: dict[str, pd.DataFrame],
    since: date | None,
    snapshot_date: date,
    late: bool,
    entry_open_passed: bool,
    dashboard_url: str | None = None,
) -> list[str]:
    """The digest for trading day `day`, split into Telegram-sized messages.

    `since` is the previous digest's day (None for the very first digest).
    `prices` must be the same frames passed to replay (python dates).
    With `dashboard_url`, the first line of each entry and exit ends with a
    `chart` link to that stock's dashboard page; without it the text has no links.
    """
    rows = [_clean(r) for r in positions.to_dict("records")]

    header = f"<b>IDX signals for {_fmt_date(day)}</b>"
    if late:
        header = f"LATE (for {_fmt_date(day)}) - {header}"

    # The market calendar (the dates of all tickers together), built once:
    # every exit line counts its days held on it.
    market = {d for frame in prices.values() for d in frame["date"]}
    sections = [
        _entries_section(rows, prices, day, entry_open_passed, dashboard_url),
        _exits_section(rows, prices, market, day, dashboard_url),
        _results_section(rows, day, since),
    ]
    sections = [s for s in sections if s]
    if not sections:
        sections = ["No new signals."]

    open_count = sum(r["status"] in ("open", "exit_signalled") for r in rows)
    footer = [
        f"Open positions: {open_count}",
        f"Snapshot: {_fmt_date(snapshot_date)}",
        html.escape(DISCLAIMER),
    ]
    text = "\n\n".join([header, *sections, "\n".join(footer)])
    return split_messages(text)


def split_messages(text: str, limit: int = 4096) -> list[str]:
    """Cut `text` into parts of at most `limit` characters, between lines only.

    Joining the parts with "\\n" gives the original text back.
    """
    parts: list[str] = []
    current: list[str] = []
    size = 0
    for line in text.split("\n"):
        if len(line) > limit:
            # Never cut mid-line; a line this long means a bug upstream.
            raise ValueError(f"a single line is longer than {limit} characters")
        added = len(line) + (1 if current else 0)  # +1 for the joining newline
        if current and size + added > limit:
            parts.append("\n".join(current))
            current, size, added = [], 0, len(line)
        current.append(line)
        size += added
    parts.append("\n".join(current))
    return parts


def decisions_for_day(positions: pd.DataFrame, day: date) -> pd.DataFrame:
    """The decisions a digest for `day` announces, in the signals.decisions layout.

    Entries: signalled today. Exits: a rule exit signalled today. An exit
    still waiting from an earlier day was logged by that day's digest, so it
    is not logged again. Time stops are announced but not logged: the engine
    counts rows to find them, which a price rewrite cannot change, and a
    logged exit flag would make the engine call them "signal" exits later.
    `logged_at` is left out: the store fills it.
    """
    out = []
    for r in (_clean(r) for r in positions.to_dict("records")):
        if r["status"] == "signalled" and r["signal_date"] == day:
            kind = "entry"
        elif _exit_signalled_on(r, day) and r["exit_reason"] == "signal":
            kind = "exit"
        else:
            continue
        out.append(
            {
                "trading_date": day,
                "strategy": r["strategy"],
                "ticker": r["ticker"],
                "kind": kind,
                "snapshot_data_end": r["snapshot_data_end"],
            }
        )
    return pd.DataFrame(out, columns=DECISION_COLUMNS)


def exits_signalled_on(positions: pd.DataFrame, day: date) -> int:
    """How many exits (rule exits and time stops) were decided on `day`."""
    rows = (_clean(r) for r in positions.to_dict("records"))
    return sum(_exit_signalled_on(r, day) for r in rows)


def _exit_signalled_on(r: dict, day: date) -> bool:
    return r["status"] == "exit_signalled" and r["exit_signal_date"] == day


# --- sections -------------------------------------------------------------


def _entries_section(rows, prices, day, entry_open_passed, dashboard_url) -> str:
    entries = [
        r for r in rows if r["status"] == "signalled" and r["signal_date"] == day
    ]
    if not entries:
        return ""
    lines = ["<b>New entries</b> (buy at the next open)"]
    for r in _sorted(entries):
        close = _price_on(prices, r["ticker"], r["signal_date"], "close_traded")
        lines.append(
            f"{_who(r)} - last close {_money(close)}{_chart_link(dashboard_url, r)}\n"
            f"  {html.escape(_describe_exit(r))}\n"
            f"  Record: {_record(r)}"
        )
        if entry_open_passed:
            lines[-1] += "\n  entry open already passed"
    return "\n".join(lines)


def _exits_section(rows, prices, market, day, dashboard_url) -> str:
    waiting = [
        r
        for r in rows
        if r["status"] == "exit_signalled"
        and r["exit_signal_date"] is not None
        and r["exit_signal_date"] <= day
    ]
    if not waiting:
        return ""
    lines = ["<b>Exits</b>"]
    for r in _sorted(waiting):
        why = EXIT_REASON_TEXT.get(r["exit_reason"], "exit")
        note = (
            f"sell at next open ({why})"
            if r["exit_signal_date"] == day
            else f"still waiting to sell ({why}): lower limit/no trade"
        )
        lines.append(
            f"{_who(r)} - {note}{_chart_link(dashboard_url, r)}\n"
            f"  {_held_text(_days_held(market, r, day))}, "
            f"{_return_so_far(prices, r, day)} before fees"
        )
    return "\n".join(lines)


def _results_section(rows, day, since) -> str:
    def after_since(d: date | None) -> bool:
        """d in (since, day]"""
        return d is not None and d <= day and (since is None or d > since)

    lines = []
    for r in _sorted(rows):
        if r["status"] in ("open", "exit_signalled", "closed") and after_since(
            r["entry_date"]
        ):
            lines.append(f"Filled: {_who(r)} at {_money(r['entry_price'])}")
        if r["status"] == "closed" and after_since(r["exit_date"]):
            reason = (r["exit_reason"] or "").replace("_", " ")
            lines.append(
                f"Closed: {_who(r)} {_pct(r['net_return'])} net, {html.escape(reason)}"
            )
        if r["status"] == "not_filled" and r["not_filled_reason"] in NOT_FILLED_TEXT:
            # Filled (or not) on the trading day after the signal, so the
            # signal day is in [since, day).
            signal = r["signal_date"]
            if signal < day and (since is None or signal >= since):
                why = NOT_FILLED_TEXT[r["not_filled_reason"]]
                lines.append(f"Not filled: {_who(r)} ({why})")
    if not lines:
        return ""
    return "\n".join(["<b>Results since last digest</b>", *lines])


# --- small helpers --------------------------------------------------------


def _clean(record: dict) -> dict:
    """A positions row with NaN/NaT turned into None and datetimes into dates."""
    out = {}
    for key, value in record.items():
        if value is None or (not isinstance(value, str) and pd.isna(value)):
            value = None
        elif isinstance(value, datetime):  # includes pandas Timestamp
            value = value.date()
        out[key] = value
    return out


def _sorted(rows):
    return sorted(rows, key=lambda r: (r["ticker"], r["strategy"]))


def _fmt_date(d: date) -> str:
    # Built by hand so it does not depend on the machine's locale.
    return f"{d:%a} {d.day} {d:%b} {d.year}"


def _chart_link(dashboard_url: str | None, r) -> str:
    """` <a href="...">chart</a>` to the stock's dashboard page, or "" without a URL.

    Ticker and strategy are percent-encoded for the query string, then the
    whole href is HTML-escaped (so the `&` between the two becomes `&amp;`).
    """
    if not dashboard_url:
        return ""
    ticker = urllib.parse.quote(r["ticker"])
    strategy = urllib.parse.quote(r["strategy"])
    href = f"{dashboard_url.rstrip('/')}/stock?ticker={ticker}&strategy={strategy}"
    return f' <a href="{html.escape(href)}">chart</a>'


def _who(r) -> str:
    """Ticker, strategy and parameters, escaped."""
    return html.escape(f"{r['ticker']} · {r['strategy']} {r['params_key']}")


def _money(value) -> str:
    return "n/a" if value is None else f"{value:,.0f}"


def _pct(value) -> str:
    return "n/a" if value is None else f"{value * 100:+.1f}%"


def _record(r) -> str:
    """Out-of-sample record and liquidity label of an entry."""
    trades, win, mean = r["oos_trades"], r["win_rate"], r["mean_net"]
    parts = [
        "n/a trades" if trades is None else f"{trades:.0f} trades",
        "win n/a" if win is None else f"win {win * 100:.0f}%",
        f"mean {_pct(mean)}",
    ]
    if r["liquidity_label"]:
        parts.append(r["liquidity_label"])
    return html.escape(" · ".join(parts))


def _describe_exit(r) -> str:
    """The strategy's exit rule with this row's parameters, in words.

    The parameters come from params_json (copied from the snapshot), never
    parsed back out of the params_key label.
    """
    params = json.loads(r["params_json"])
    return STRATEGIES[r["strategy"]](**params).describe_exit()


def _price_on(prices, ticker, day, column):
    """`column` of `ticker` on `day`, or None when the price is not there."""
    frame = prices.get(ticker)
    if frame is None:
        return None
    hit = frame.loc[frame["date"] == day, column]
    return None if hit.empty else float(hit.iloc[0])


def _held_text(days: int) -> str:
    return f"{days} day held" if days == 1 else f"{days} days held"


def _days_held(market: set[date], r, day) -> int:
    """Market trading days after the entry day, up to `day`.

    Counted on the market calendar (`market`: the dates of all tickers
    together), so a suspended ticker with no rows still ages, as in
    fct_signal.
    """
    return sum(r["entry_date"] < d <= day for d in market)


def _return_so_far(prices, r, day) -> str:
    """Latest close on or before `day` over the entry open, minus 1."""
    frame = prices.get(r["ticker"])
    entry_open = _price_on(prices, r["ticker"], r["entry_date"], "adj_open")
    if frame is None or entry_open is None:
        return "n/a"
    seen = frame[frame["date"] <= day]
    if seen.empty:
        return "n/a"
    return _pct(float(seen["adj_close"].iloc[-1]) / entry_open - 1)
