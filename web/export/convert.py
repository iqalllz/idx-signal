"""Small conversions every page uses: from pandas values to what JSON can hold."""

import json
import re
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

import common
import records
import rules
from idx_signal.config import TZ
from idx_signal.signals.calendar import OPENS_HOUR

# The IDX company list cuts names off at this many characters.
NAME_LIMIT = 30


def number(value) -> float | int | None:
    """A plain Python number, or None: JSON has no NaN and no numpy types."""
    if common.is_missing(value):
        return None
    return value.item() if hasattr(value, "item") else value


def text(value) -> str | None:
    return None if common.is_missing(value) else str(value)


def day_text(value) -> str | None:
    """A date as '2026-12-22'."""
    return None if common.is_missing(value) else f"{value:%Y-%m-%d}"


def to_json(page) -> str:
    # allow_nan=False: a NaN is not JSON, and would break the page in the browser.
    return json.dumps(page, allow_nan=False, ensure_ascii=False, separators=(",", ":"))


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


def past_trades(returns: list[float]) -> dict:
    """Every past trade, and what they add up to. No trades: only an empty list."""
    record = records.summarise(returns)
    if record is None:
        return {"returns": []}
    return {
        "returns": sorted(returns),
        "won": record.won,
        "typical": record.typical,
        "average": record.average,
        "worst": record.worst,
        "without_best": record.without_best,
    }


def days_left(row) -> int | None:
    """Trading days until the rule sells at the latest; None when unknown."""
    if common.is_missing(row.days_held):
        return None
    params = common.read_params(row.params_json)
    return rules.max_days(row.strategy, params) - int(row.days_held)
