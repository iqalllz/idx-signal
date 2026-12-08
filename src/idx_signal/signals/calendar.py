"""Trading-day freshness: is a missing price today a holiday or a failure?

The evening signal job needs to tell two situations apart:
  - "IDX was closed today" (weekend or listed holiday): nothing to do, not an error.
  - "IDX was open but today's prices did not arrive": something is wrong, alert.
Holidays come from seeds/idx_holidays.csv (columns: date, description).
"""

import csv
from dataclasses import dataclass
from datetime import date
from pathlib import Path

DEFAULT_PATH = Path(__file__).resolve().parents[3] / "seeds" / "idx_holidays.csv"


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


def check_freshness(
    today: date, latest_trading_date: date | None, holidays: dict[date, str]
) -> Freshness:
    """Classify today's price data as fresh, weekend, holiday or stale."""
    if latest_trading_date == today:
        return Freshness("fresh", "prices for today are present")
    if today.weekday() >= 5:  # Saturday = 5, Sunday = 6
        return Freshness("weekend", "IDX is closed on weekends")
    if today in holidays:
        return Freshness("holiday", f"IDX holiday: {holidays[today]}")

    # A weekday that is not a listed holiday and has no prices: treat as a failure.
    note = f"no prices for {today}; latest is {latest_trading_date}"
    if not any(day.year == today.year for day in holidays):
        # Without this hint, a missing seed year would look like a data failure.
        note += f"; holiday list does not cover {today.year}"
    return Freshness("stale", note)
