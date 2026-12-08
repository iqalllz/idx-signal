from datetime import date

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
