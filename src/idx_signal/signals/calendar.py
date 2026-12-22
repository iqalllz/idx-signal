"""Trading-day freshness: is a missing price a holiday or a failure?

The signal job needs to tell two situations apart:
  - "IDX was closed" (weekend or listed holiday): no new prices, not an error.
  - "IDX was open but the prices did not arrive": something is wrong, alert.
"Evening" is the day the run works for, not the calendar date: a run that
starts at 05:00 still covers the evening before (config.last_evening_jakarta).
Holidays come from seeds/idx_holidays.csv (columns: date, description).

A third situation looks like the second: Yahoo has not finished the day yet.
GitHub starts the evening run hours late, often between midnight and 05:00,
and at that hour Yahoo can still lack the day or its closing prices. So
missing prices only count as a failure from PRICES_DUE_HOUR the next morning
(prices_due); before that the run waits for a later one.
"""

import csv
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from idx_signal.config import TZ

DEFAULT_PATH = Path(__file__).resolve().parents[3] / "seeds" / "idx_holidays.csv"
OPENS_HOUR = 9  # IDX opens at 09:00 Jakarta time
# Yahoo has finished a trading day by this hour the next morning (Jakarta).
# Seen in December 2026: rows or closes still missing at 03:16 and 04:24,
# complete by 05:06. 07:00 leaves margin and still alerts two hours before
# the open, when the digest is still useful.
PRICES_DUE_HOUR = 7


@dataclass(frozen=True)
class Freshness:
    """status is one of: fresh, weekend, holiday, stale."""

    status: str
    note: str


def load_holidays(path: Path | None = None) -> dict[date, str]:
    """Read the holiday seed into {date: description}, skipping '#' comment lines."""
    with open(path or DEFAULT_PATH, newline="", encoding="utf-8") as f:
        rows = (line for line in f if not line.lstrip().startswith("#"))
        return {
            date.fromisoformat(row["date"]): row["description"]
            for row in csv.DictReader(rows)
        }


def _is_closed(day: date, holidays: dict[date, str]) -> bool:
    return day.weekday() >= 5 or day in holidays  # Saturday = 5, Sunday = 6


def last_trading_day(evening: date, holidays: dict[date, str]) -> date:
    """The trading day a run on this evening must cover.

    The evening itself when IDX was open, else the trading day before the
    weekend or holiday.
    """
    day = evening
    while _is_closed(day, holidays):
        day -= timedelta(days=1)
    return day


def next_open_passed(day: date, now: datetime, holidays: dict[date, str]) -> bool:
    """Has the market already opened again after trading day `day`?

    `now` is Jakarta time. True means "buy at the next open" comes too late.
    """
    next_day = day + timedelta(days=1)
    while _is_closed(next_day, holidays):
        next_day += timedelta(days=1)
    return (now.date(), now.hour) >= (next_day, OPENS_HOUR)


def check_freshness(
    evening: date, latest_trading_date: date | None, holidays: dict[date, str]
) -> Freshness:
    """Classify the price data on this evening as fresh, weekend, holiday or stale.

    Missing prices are checked first: a weekend or holiday is only a reason to
    be quiet when the trading day before it did arrive.
    """
    expected = last_trading_day(evening, holidays)
    if latest_trading_date is None or latest_trading_date < expected:
        # IDX was open that day (as far as the list knows) but has no prices.
        note = f"no prices for {expected}; latest is {latest_trading_date}"
        if not any(day.year == expected.year for day in holidays):
            # Without this hint, a missing seed year would look like a data failure.
            note += f"; holiday list does not cover {expected.year}"
        return Freshness("stale", note)
    if latest_trading_date >= evening:
        return Freshness("fresh", f"prices for {evening} are present")
    if evening.weekday() >= 5:
        return Freshness("weekend", "IDX is closed on weekends")
    return Freshness("holiday", f"IDX holiday: {holidays[evening]}")


def first_missing_day(
    latest_trading_date: date | None, expected: date, holidays: dict[date, str]
) -> date:
    """The oldest trading day without prices: the one that has waited longest.

    The trading day after the latest one loaded, or `expected` when nothing is
    loaded. Only meaningful when the data is stale (latest < expected).
    """
    if latest_trading_date is None:
        return expected
    day = latest_trading_date + timedelta(days=1)
    while _is_closed(day, holidays):
        day += timedelta(days=1)
    return day


def prices_due(day: date) -> datetime:
    """When missing prices for trading day `day` become a failure (Jakarta).

    PRICES_DUE_HOUR on the next calendar day: a Friday's prices are due on
    Saturday morning, not on Monday.
    """
    return datetime.combine(
        day + timedelta(days=1), time(PRICES_DUE_HOUR), tzinfo=ZoneInfo(TZ)
    )
