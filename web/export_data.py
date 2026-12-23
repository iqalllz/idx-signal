"""Write the facts of the Today page to one JSON file, for the React app.

    uv run python web/export_data.py web/public/today.json

The browser gets this file and nothing else: no database, no token. All the
arithmetic happens here, with the same functions the Streamlit page uses, so
the two pages cannot disagree; React only draws.

It lives here and not in dashboard/ because it also needs the pipeline package
(for the holidays). The Streamlit app must never import that package.

The file names stocks and signals. It is private: web/public/today.json is in
.gitignore, and this script prints counts only.
"""

import json
import os
import re
import sys
from datetime import date, datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import duckdb

from idx_signal.config import TZ
from idx_signal.signals.calendar import OPENS_HOUR, load_holidays

# The dashboard's modules import each other as top-level names, so its folder has
# to be on the path before they are imported.
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "dashboard"))

import common
import queries
import records
import rules

# Days on the price chart of a new signal: about three months, and still a bar
# of a few pixels per day on a phone.
CHART_DAYS = 60

# The IDX company list cuts names off at this many characters.
NAME_LIMIT = 30

# What the attached share must be (see docs/setup/dashboard.md).
SHARE_PATH = "_share/idx_signal_dashboard/"


# --- connection -----------------------------------------------------------------


def connect_local(path: str) -> duckdb.DuckDBPyConnection:
    """A DuckDB file, read-only, under the name `idx` that every query uses."""
    con = duckdb.connect()
    quoted = path.replace("'", "''")
    con.execute(f"ATTACH '{quoted}' AS idx (READ_ONLY)")
    return con


def connect_share(token: str) -> duckdb.DuckDBPyConnection:
    """MotherDuck, reading the dashboard's read-only share.

    MotherDuck remembers the shares an account has attached, so `idx` is already
    there. Anything else under that name is refused instead of read.
    """
    con = duckdb.connect("md:", config={"motherduck_token": token})
    row = con.execute(
        "SELECT path FROM duckdb_databases() WHERE database_name = 'idx'"
    ).fetchone()
    if row is None or not (row[0] or "").startswith(SHARE_PATH):
        raise RuntimeError("The dashboard share is not attached as idx.")
    return con


# --- small conversions ----------------------------------------------------------


def number(value) -> float | int | None:
    """A plain Python number, or None: JSON has no NaN and no numpy types."""
    if common.is_missing(value):
        return None
    return value.item() if hasattr(value, "item") else value


def text(value) -> str | None:
    return None if common.is_missing(value) else str(value)


def short_name(name) -> str:
    """The company name without 'Tbk.', which every listed company has."""
    if common.is_missing(name):
        return ""
    # A name of exactly the limit may be cut inside the suffix: 'Tb' or 'T'.
    suffix = r"\s+T(bk?)?\.?$" if len(name) == NAME_LIMIT else r"\s+Tbk\.?$"
    return re.sub(suffix, "", name)


def next_open(day: date, holidays: dict[date, str]) -> datetime:
    """When the market opens again after trading day `day` (Jakarta time)."""
    following = day + timedelta(days=1)
    while following.weekday() >= 5 or following in holidays:
        following += timedelta(days=1)
    return datetime.combine(following, time(OPENS_HOUR), tzinfo=ZoneInfo(TZ))


# --- the parts of the page --------------------------------------------------------


def _record(returns: list[float]) -> dict:
    """Every past trade, and what they add up to. No trades: only an empty list."""
    record = records.summarise(returns)
    if record is None:
        return {"returns": []}
    return {
        "returns": sorted(returns),
        "won": record.won,
        "typical": record.typical,
        "average": record.average,
        "without_best": record.without_best,
    }


def _position(row, past) -> dict:
    """What a new signal and a held position have in common."""
    same = (past["ticker"] == row.ticker) & (past["strategy"] == row.strategy)
    returns = [float(value) for value in past.loc[same, "net_return"].dropna()]
    record = records.summarise(returns)
    quoted = None
    if record is not None and common.quoted_differs(row, record):
        quoted = {"trades": int(row.oos_trades), "average": number(row.mean_net)}
    return {
        "ticker": row.ticker,
        "strategy": row.strategy,
        "rule": rules.name(row.strategy),
        "name": short_name(row.company_name),
        "last_close": number(row.last_close),
        "thin": row.liquidity_label == "thin",
        "record": _record(returns),
        "quoted": quoted,
    }


def _signal(row, past, prices) -> dict:
    """A new signal: why it fired, and the days that led up to it."""
    seen = prices[prices["ticker"] == row.ticker]
    params = common.read_params(row.params_json)
    days = seen[seen["close_traded"].notna()].tail(CHART_DAYS)
    parent = rules.BUILT_ON.get(row.strategy, (row.strategy,))[0]
    ratio = rules.volume_ratio(seen) if parent == "volume_spike" and len(seen) else None
    return _position(row, past) | {
        "why": rules.why(row.strategy, params, seen) if len(seen) else "",
        "volume_ratio": ratio,
        "move": number(seen["return_1d"].iloc[-1]) if len(seen) else None,
        "days": [
            {
                "date": f"{day.date:%Y-%m-%d}",
                "close": number(day.close_traded),
                "volume": number(day.volume) or 0,
            }
            for day in days.itertuples()
        ],
    }


def _held(row, past) -> dict:
    """A held position: its result so far, and how long the rule may keep it."""
    longest = rules.max_days(row.strategy, common.read_params(row.params_json))
    held = number(row.days_held)
    return _position(row, past) | {
        "result": number(row.return_to_date),
        "max_days": longest,
        "days_left": None if held is None else longest - int(held),
        "sold_because": rules.EXIT_REASONS.get(text(row.exit_reason)),
    }


def _finished(row) -> dict:
    """A signal that ended: sold with a result, or never bought."""
    bought = row.status == "closed"
    reason = rules.NOT_FILLED.get(row.not_filled_reason, "not filled")
    return {
        "ticker": row.ticker,
        "strategy": row.strategy,
        "rule": rules.name(row.strategy),
        "ended": f"{row.ended:%Y-%m-%d}",
        "result": number(row.net_return) if bought else None,
        "not_bought": None if bought else reason,
    }


def today(con) -> dict:
    """Everything the Today page shows. `day` is None before the first digest."""
    day = queries.latest_digest_day(con)
    if day is None:
        return {"day": None}
    rows = queries.today_rows(con, day)
    past = queries.past_returns(con)
    prices = queries.signal_prices(con, day)
    index = queries.index_move(con)
    newest = queries.data_end(con)

    def section(name: str):
        return rows[rows["section"] == name].itertuples()

    return {
        "day": day.isoformat(),
        "next_open": next_open(day, load_holidays()).isoformat(),
        "late": queries.digest_is_late(con, day),
        "prices_until": newest.isoformat() if newest else None,
        "index": index and index | {"date": index["date"].isoformat()},
        "signals": [_signal(row, past, prices) for row in section("new")],
        "to_sell": [_held(row, past) for row in section("exit")],
        "held": [_held(row, past) for row in section("open")],
        "finished": [
            _finished(row) for row in queries.recent_results(con, day).itertuples()
        ],
    }


# --- the file ---------------------------------------------------------------------


def to_json(page: dict) -> str:
    # allow_nan=False: a NaN is not JSON, and would break the page in the browser.
    return json.dumps(page, allow_nan=False, ensure_ascii=False)


def summary(page: dict) -> str:
    """One line for the log: counts, never tickers."""
    if page["day"] is None:
        return "no digest yet"
    return (
        f"{page['day']}: {len(page['signals'])} new, {len(page['to_sell'])} to sell,"
        f" {len(page['held'])} held, {len(page['finished'])} finished"
    )


def main(target: str) -> None:
    local = os.environ.get("IDX_DASHBOARD_DB")
    token = os.environ.get("MOTHERDUCK_TOKEN")
    if not local and not token:
        sys.exit("Set IDX_DASHBOARD_DB (a local file) or MOTHERDUCK_TOKEN.")
    try:
        with connect_local(local) if local else connect_share(token) as con:
            page = today(con)
    except duckdb.Error as error:
        # The driver's text can contain the share's address, so only the type.
        sys.exit(f"Cannot read the data ({type(error).__name__}).")
    path = Path(target)
    path.parent.mkdir(parents=True, exist_ok=True)
    # Write next to it, then swap: the page never reads half a file.
    half = path.with_suffix(".tmp")
    half.write_text(to_json(page), encoding="utf-8")
    half.replace(path)
    print(summary(page))


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("Usage: python web/export_data.py <file.json>")
    main(sys.argv[1])
