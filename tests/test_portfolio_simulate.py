"""Tests for the day-by-day simulator: every balance here is worked out by hand."""

from datetime import date, timedelta
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from idx_signal.portfolio.simulate import Limits, prepare, simulate, worst_fall

# Consecutive days are enough: the simulator only knows "the next day in the list".
DAYS = [date(2026, 1, 5) + timedelta(days=i) for i in range(200)]
FEES = SimpleNamespace(buy_fee=lambda day: 0.002)
SMALL = Limits(1_000_000, max_positions=2, max_new_per_day=1)


def frame(closes, opens=None, adv=1e12, skip=()):
    """One stock's prices from DAYS[0]; `skip` leaves out whole days (suspended)."""
    out = pd.DataFrame(
        {
            "date": DAYS[: len(closes)],
            "adj_open": [float(p) for p in (opens or closes)],
            "adj_close": [float(p) for p in closes],
            "adv20": adv,
        }
    )
    return out.drop(index=list(skip)).reset_index(drop=True)


def trade(ticker, signal, entry, exit_, price, net, reason="signal"):
    """One row of backtest.trades; the days are positions in DAYS."""
    return {
        "strategy": "ma_cross",
        "ticker": ticker,
        "entry_signal_date": DAYS[signal],
        "entry_date": DAYS[entry],
        "entry_price": float(price),
        "exit_date": DAYS[exit_],
        "exit_reason": reason,
        "net_return": net,
    }


def replay(rows, prices, n_days, limits=SMALL, priority=None):
    book = prepare(pd.DataFrame(rows), prices, DAYS[:n_days], FEES)
    if priority is None:
        priority = np.arange(len(rows))
    return simulate(book, np.asarray(priority, dtype=float), limits)


def test_one_trade_by_hand():
    # Half of Rp1m buys 5 lots at 1,000 = 500,000. Bought on day 1, sold on day 3.
    prices = {"AAAA": frame([1000, 1010, 1020, 1100, 1100], opens=[1000] * 5)}
    run = replay([trade("AAAA", 0, 1, 3, 1000, 0.10)], prices, 5)
    assert run.balance == pytest.approx(
        [
            1_000_000,
            500_000 + 500_000 * 0.998 * 1.01,
            500_000 + 500_000 * 0.998 * 1.02,
            1_050_000,
            1_050_000,
        ]
    )
    assert list(run.taken) == [0]


def test_split_or_dividend_during_a_hold_is_not_a_loss():
    # The adjusted price is flat; the traded one was twice as high before a split.
    prices = {"AAAA": frame([500] * 5)}
    run = replay([trade("AAAA", 0, 1, 3, 1000, 0.0)], prices, 5)
    assert run.balance[1:3] == pytest.approx([999_000, 999_000])


def test_lot_too_expensive_takes_the_next_stock():
    prices = {"AAAA": frame([6000] * 5), "BBBB": frame([1000] * 5)}
    rows = [trade("AAAA", 0, 1, 3, 6000, 0.1), trade("BBBB", 0, 1, 3, 1000, 0.1)]
    assert list(replay(rows, prices, 5).taken) == [1]


def test_priority_decides_who_is_bought():
    prices = {"AAAA": frame([1000] * 5), "BBBB": frame([1000] * 5)}
    rows = [trade("AAAA", 0, 1, 3, 1000, 0.1), trade("BBBB", 0, 1, 3, 1000, 0.1)]
    assert list(replay(rows, prices, 5, priority=[2, 1]).taken) == [1]


def test_five_percent_limit_shrinks_the_buy():
    # 5% of 4,000,000 = 200,000 = 2 lots, although the stake would buy 5.
    prices = {"AAAA": frame([1000] * 5, adv=4_000_000)}
    run = replay([trade("AAAA", 0, 1, 3, 1000, 0.5)], prices, 5)
    assert run.balance[1] == pytest.approx(800_000 + 200_000 * 0.998)
    assert run.balance[-1] == pytest.approx(1_100_000)


def test_the_limit_is_measured_on_the_signal_day():
    prices = {"AAAA": frame([1000] * 5, adv=[4_000_000, 1e12, 1e12, 1e12, 1e12])}
    run = replay([trade("AAAA", 0, 1, 3, 1000, 0.5)], prices, 5)
    assert run.balance[-1] == pytest.approx(1_100_000)


def test_unknown_adv_is_not_bought():
    prices = {"AAAA": frame([1000] * 5, adv=float("nan"))}
    assert len(replay([trade("AAAA", 0, 1, 3, 1000, 0.1)], prices, 5).taken) == 0


def test_new_buys_per_day_limit():
    prices = {t: frame([1000] * 5) for t in ("AAAA", "BBBB")}
    rows = [trade(t, 0, 1, 3, 1000, 0.1) for t in ("AAAA", "BBBB")]
    assert list(replay(rows, prices, 5).taken) == [0]
    both = Limits(1_000_000, max_positions=2, max_new_per_day=2)
    assert list(replay(rows, prices, 5, both).taken) == [0, 1]


def test_position_limit():
    names = ("AAAA", "BBBB", "CCCC")
    prices = {t: frame([1000] * 9) for t in names}
    rows = [trade(t, i, i + 1, 8, 1000, 0.1) for i, t in enumerate(names)]
    assert list(replay(rows, prices, 9).taken) == [0, 1]


def test_sale_money_and_place_are_free_the_next_day():
    names = ("AAAA", "BBBB", "CCCC")
    prices = {t: frame([1000] * 9) for t in names}
    rows = [
        trade("AAAA", 0, 1, 3, 1000, 0.1),
        trade("BBBB", 2, 3, 6, 1000, 0.1),
        trade("CCCC", 3, 4, 6, 1000, 0.1),
    ]
    one = Limits(1_000_000, max_positions=1, max_new_per_day=2)
    assert list(replay(rows, prices, 9, one).taken) == [0, 2]


def test_stock_already_held_is_skipped():
    prices = {"AAAA": frame([1000] * 9)}
    rows = [trade("AAAA", 0, 1, 6, 1000, 0.1), trade("AAAA", 2, 3, 7, 1000, 0.1)]
    assert list(replay(rows, prices, 9).taken) == [0]


def test_bought_and_sold_on_the_same_day():
    prices = {"AAAA": frame([1000] * 5)}
    run = replay([trade("AAAA", 0, 1, 1, 1000, -0.05)], prices, 5)
    assert run.balance[1:] == pytest.approx([975_000] * 4)


def test_open_trade_is_valued_not_sold():
    prices = {"AAAA": frame([1000, 1000, 1100, 1200])}
    rows = [trade("AAAA", 0, 1, 3, 1000, 0.5, reason="open_at_end")]
    run = replay(rows, prices, 4)
    assert run.balance[-1] == pytest.approx(500_000 + 500_000 * 0.998 * 1.2)


def test_suspended_stock_keeps_its_last_price():
    prices = {"AAAA": frame([1000, 1000, 1100, 9999, 9999, 1200, 1200], skip=(3, 4))}
    run = replay([trade("AAAA", 0, 1, 6, 1000, 0.2)], prices, 7)
    assert run.balance[3] == run.balance[4] == run.balance[2]
    assert not np.isnan(run.balance).any()


def test_a_stock_that_stops_trading_for_good_is_never_sold():
    # The backtest closes it at its last price, because it knows that no trading
    # follows. On the day itself nobody knew: the money and the place stay stuck.
    prices = {
        "AAAA": frame([1000, 1000, 1100]),
        "BBBB": frame([1000] * 9),
    }
    rows = [
        trade("AAAA", 0, 1, 2, 1000, 0.09, reason="forced_exit"),
        trade("BBBB", 4, 5, 7, 1000, 0.1),
    ]
    one = Limits(1_000_000, max_positions=1, max_new_per_day=1)
    run = replay(rows, prices, 9, one)
    assert list(run.taken) == [0]
    assert run.balance[2:] == pytest.approx([1_000_000 * 0.998 * 1.1] * 7)


def test_a_missing_close_keeps_the_last_price():
    prices = {"AAAA": frame([1000, 1000, 1100, float("nan"), 1200], opens=[1000] * 5)}
    run = replay([trade("AAAA", 0, 1, 4, 1000, 0.2)], prices, 5)
    assert run.balance[3] == run.balance[2]


def test_running_out_of_money():
    # One position at a time, each loses 89%: 1,000,000 -> 110,000 (one
    # lot and 10,000 left) -> 21,000, and then no lot can be paid any more.
    rows = [trade("AAAA", 3 * i, 3 * i + 1, 3 * i + 2, 1000, -0.89) for i in range(40)]
    one = Limits(1_000_000, max_positions=1, max_new_per_day=1)
    run = replay(rows, {"AAAA": frame([1000] * 125)}, 125, one)
    assert list(run.taken) == [0, 1]
    assert len(run.balance) == 125
    assert run.balance[-1] == pytest.approx(21_000)
    assert (run.balance >= 0).all()


def test_one_position_compounds():
    nets = [0.1, -0.2, 0.3]
    rows = [
        trade("AAAA", 3 * i, 3 * i + 1, 3 * i + 2, 1, n) for i, n in enumerate(nets)
    ]
    big = Limits(1e12, max_positions=1, max_new_per_day=1)
    run = replay(rows, {"AAAA": frame([1] * 12, adv=1e15)}, 12, big)
    assert run.balance[-1] / 1e12 == pytest.approx(1.1 * 0.8 * 1.3, rel=1e-6)


def test_invested_share():
    # Nothing on day 0, then about half of the money for the other three days.
    prices = {"AAAA": frame([1000] * 4)}
    rows = [trade("AAAA", 0, 1, 3, 1000, 0.0, reason="open_at_end")]
    run = replay(rows, prices, 4)
    assert run.invested_share == pytest.approx(3 / 4 * (499_000 / 999_000))


def test_without_trades_the_balance_is_flat():
    book = prepare(
        pd.DataFrame([trade("AAAA", 0, 1, 3, 1000, 0.1)]).head(0), {}, DAYS[:3], FEES
    )
    run = simulate(book, np.zeros(0), SMALL)
    assert list(run.balance) == [1_000_000] * 3
    assert run.invested_share == 0


def test_worst_fall():
    assert worst_fall(np.array([90, 120, 60, 130]), 100) == pytest.approx(-0.5)
    assert worst_fall(np.array([110, 120]), 100) == 0
    assert worst_fall(np.array([90]), 100) == pytest.approx(-0.1)
