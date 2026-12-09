from datetime import date

from idx_signal.signals.calendar import check_freshness, load_holidays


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
