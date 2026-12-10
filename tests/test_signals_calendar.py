from datetime import date, datetime

import pytest

from idx_signal.signals.calendar import (
    check_freshness,
    last_trading_day,
    load_holidays,
    next_open_passed,
)

XMAS = {
    date(2026, 12, 24): "Cuti Bersama Natal",
    date(2026, 12, 25): "Natal",
}


def d(y, m, day):
    return date(y, m, day)


def test_fresh():
    assert check_freshness(d(2026, 12, 8), d(2026, 12, 8), {}).status == "fresh"


def test_weekend():
    assert check_freshness(d(2026, 12, 12), d(2026, 12, 11), {}).status == "weekend"


def test_listed_holiday():
    assert (
        check_freshness(
            d(2026, 12, 25), d(2026, 12, 24), {d(2026, 12, 25): "Christmas"}
        ).status
        == "holiday"
    )


@pytest.mark.parametrize(
    ("evening", "trading_day"),
    [
        (date(2026, 12, 8), date(2026, 12, 8)),  # a Tuesday: itself
        (date(2026, 12, 12), date(2026, 12, 11)),  # Saturday -> Friday
        (date(2026, 12, 13), date(2026, 12, 11)),  # Sunday -> Friday
        # Sunday after a Thursday-Friday holiday -> Wednesday
        (date(2026, 12, 27), date(2026, 12, 23)),
    ],
)
def test_last_trading_day(evening, trading_day):
    assert last_trading_day(evening, XMAS) == trading_day


def test_weekend_without_fridays_prices_is_stale_not_quiet():
    f = check_freshness(d(2026, 12, 12), d(2026, 12, 10), XMAS)
    assert f.status == "stale" and "no prices for 2026-12-11" in f.note


def test_holiday_without_the_previous_trading_day_is_stale():
    f = check_freshness(d(2026, 12, 25), d(2026, 12, 22), XMAS)
    assert f.status == "stale" and "no prices for 2026-12-23" in f.note


def test_trading_on_a_listed_holiday_is_fresh():
    # The holiday list is second-hand and can be wrong; the prices win.
    assert check_freshness(d(2026, 12, 25), d(2026, 12, 25), XMAS).status == "fresh"


@pytest.mark.parametrize(
    ("now", "passed"),
    [
        (datetime(2026, 12, 8, 18, 17), False),  # on time, the same evening
        (datetime(2026, 12, 9, 7, 19), False),  # late, but before the open
        (datetime(2026, 12, 9, 9, 0), True),  # the market has opened
        (datetime(2026, 12, 10, 1, 0), True),
    ],
)
def test_next_open_passed_on_weekdays(now, passed):
    assert next_open_passed(d(2026, 12, 8), now, XMAS) is passed


def test_next_open_passed_skips_weekends_and_holidays():
    friday, wednesday = d(2026, 12, 11), d(2026, 12, 23)
    assert not next_open_passed(friday, datetime(2026, 12, 12, 11, 0), XMAS)
    assert next_open_passed(friday, datetime(2026, 12, 14, 9, 0), XMAS)
    assert not next_open_passed(wednesday, datetime(2026, 12, 25, 11, 0), XMAS)
    assert next_open_passed(wednesday, datetime(2026, 12, 28, 9, 0), XMAS)


def test_stale_weekday():
    assert (
        check_freshness(d(2026, 12, 8), d(2026, 12, 7), {d(2026, 1, 1): "x"}).status
        == "stale"
    )  # [RF 5]


def test_stale_uncovered_year_says_so():  # [RF 5]
    f = check_freshness(d(2028, 3, 1), d(2028, 2, 29), {d(2026, 1, 1): "x"})
    assert f.status == "stale" and "does not cover 2028" in f.note


def test_no_prices_at_all_is_stale():
    assert check_freshness(d(2026, 12, 8), None, {}).status == "stale"


def test_seed_parses_and_is_weekdays_only():
    h = load_holidays()
    assert h and all(day.weekday() < 5 for day in h)


def test_seed_has_known_dates():
    h = load_holidays()
    assert d(2026, 8, 17) in h and d(2026, 12, 31) in h
    assert d(2026, 5, 29) not in h  # IDX traded on this day
