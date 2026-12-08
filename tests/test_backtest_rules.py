from datetime import date, timedelta

import pytest

from idx_signal.backtest.rules import Rules, tick_size


def test_tick_size_bands():
    assert [tick_size(p) for p in (199, 200, 498, 500, 1995, 2000, 4990, 5000)] == [
        1,
        2,
        2,
        5,
        5,
        10,
        10,
        25,
    ]


def test_fees_default():
    r = Rules.load()
    assert (
        r.buy_fee(date(2024, 5, 2)) == 0.0015 and r.sell_fee(date(2024, 5, 2)) == 0.0025
    )


def test_ara_rounds_down_to_tick():
    r = Rules.load()
    # 1,000 * 1.25 = 1,250 is on the Rp5 grid; 1,003 * 1.25 = 1,253.75 -> 1,250
    assert r.ara_price(1000, date(2024, 5, 2)) == 1250
    assert r.ara_price(1003, date(2024, 5, 2)) == 1250


def test_arb_rounds_up_to_tick():
    r = Rules.load()
    # 1,003 * 0.75 = 752.25 -> up to the next Rp5 step, 755 (stays above the raw limit)
    assert r.arb_price(1003, date(2024, 5, 2)) == 755


def test_arb_uses_rule_in_force_on_that_day():
    r = Rules.load()
    # One date inside each regime, prev close 1,000 (band 200-5,000):
    assert (
        r.arb_price(1000, date(2022, 6, 1)) == 930
    )  # 7% asymmetric (2020 - 4 Jun 2023)
    assert (
        r.arb_price(1000, date(2023, 7, 3)) == 850
    )  # step 1: 15% (5 Jun - 3 Sep 2023)
    assert (
        r.arb_price(1000, date(2024, 5, 2)) == 750
    )  # symmetric 25% (4 Sep 2023 - 7 Apr 2025)
    assert (
        r.arb_price(1000, date(2025, 6, 2)) == 850
    )  # 15% again (8 Apr 2025 - 18 Oct 2026)
    assert r.arb_price(1000, date(2026, 11, 2)) == 930  # 7% (19 Oct - 31 Dec 2026)


def test_arb_depends_on_price_band():
    r = Rules.load()
    # Symmetric era: 35% below Rp200, 25% to Rp5,000, 20% above.
    assert r.arb_price(100, date(2024, 5, 2)) == 65
    assert r.arb_price(10000, date(2024, 5, 2)) == 8000
    # ARA bands never changed in the period: same 35/25/20 in 2022.
    assert r.ara_price(100, date(2022, 6, 1)) == 135


def test_latest_regimes_are_open_ended_so_2027_works():
    r = Rules.load()
    assert r.arb_price(1000, date(2027, 3, 1)) == 930
    assert r.ara_price(1000, date(2027, 3, 1)) == 1250
    assert r.buy_fee(date(2027, 3, 1)) == 0.0015
    last = r._table.sort_values("valid_from").groupby(["rule", "price_min"]).tail(1)
    assert (last["valid_to"] == date.max).all()


def test_exactly_one_row_matches_everywhere():
    r = Rules.load()
    prices = [50, 199, 200, 200.01, 4999, 5000, 5000.01, 100000]
    day = date(2021, 12, 1)
    while day <= date(2027, 12, 31):
        for p in prices:
            r.ara_price(p, day)  # _value raises unless exactly one row matches
            r.arb_price(p, day)
        r.buy_fee(day)
        r.sell_fee(day)
        day += timedelta(days=7)
    # Weekly steps miss regime edges, so check every boundary +/- 1 day too.
    edges = set(r._table["valid_from"])
    for e in edges:
        for d in (e - timedelta(days=1), e, e + timedelta(days=1)):
            if d >= date(2021, 12, 1):
                for p in prices:
                    r.arb_price(p, d)
                    r.ara_price(p, d)


def test_date_before_history_raises():
    with pytest.raises(ValueError, match="expected 1"):
        Rules.load().arb_price(1000, date(2021, 11, 30))


def test_load_rejects_gap_in_table(tmp_path):
    path = tmp_path / "rules.csv"
    path.write_text(
        "rule,valid_from,valid_to,board,price_min,price_max,value\n"
        "buy_fee,2021-12-01,2022-12-31,*,,,0.0015\n"
        "buy_fee,2023-02-01,,*,,,0.0015\n"
    )
    with pytest.raises(ValueError, match="gap or overlap"):
        Rules.load(path)


def test_load_rejects_missing_open_end(tmp_path):
    path = tmp_path / "rules.csv"
    path.write_text(
        "rule,valid_from,valid_to,board,price_min,price_max,value\n"
        "buy_fee,2021-12-01,2022-12-31,*,,,0.0015\n"
    )
    with pytest.raises(ValueError, match="blank valid_to"):
        Rules.load(path)
