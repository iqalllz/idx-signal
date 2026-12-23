"""Chance-baseline tests: random entry dates, same holding lengths, same fill rules."""

from datetime import date
from itertools import pairwise
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from idx_signal.backtest.baseline import (
    chance_baseline,
    random_averages,
    random_entries,
    simulate_random,
)
from idx_signal.backtest.rules import Rules

DATA_END = date(2024, 12, 31)
GROWTH = 1.003  # per day; a 2-day hold gains ~0.6%, more than the ~0.4% fees


@pytest.fixture(scope="module")
def rules():
    return Rules.load()


def rising_stock(start=date(2022, 1, 3), end=DATA_END, adv20=1e12):
    """Up 0.3% every day: any trade held 2+ days makes money after fees."""
    dates = pd.bdate_range(start, end).date
    n = len(dates)
    close = 1000 * GROWTH ** np.arange(n)
    open_ = np.r_[close[0], close[:-1]]  # opens at yesterday's close
    return pd.DataFrame(
        {
            "date": dates,
            "trading_day_index": range(n),
            "open_traded": open_,
            "close_traded": close,
            "adj_open": open_,
            "adj_high": close,
            "adj_low": open_,
            "adj_close": close,
            "volume": 1e6,
            "value_traded": 1e12,
            "has_trade": True,
            "split_factor_after": 1.0,
            "adv20": adv20,
        }
    )


def oos_trades(strategy, ticker, n, holding, year=2023, reason="signal"):
    """Minimal out-of-sample trades table (only the columns the baseline reads)."""
    d = date(year, 3, 1)
    return pd.DataFrame(
        {
            "strategy": strategy,
            "fold": str(year),
            "ticker": ticker,
            "entry_date": [d] * n,
            "holding_days": holding,
            "net_return": 0.01,
            "exit_reason": reason,
        }
    )


WINDOW = date(2023, 1, 1)  # out-of-sample window: 2023-01-01 -> data end


def assert_no_overlap(draws):
    """The next signal row (fill - 1) is at or after the previous exit row."""
    for (f1, h1), (f2, _) in pairwise(draws):
        assert f2 - 1 >= f1 + h1


def test_baseline_keeps_holding_lengths_and_trade_counts():
    frame = rising_stock()
    holdings = [3, 5, 5, 10, 1, 20]
    for seed in range(20):
        draws = random_entries(frame, holdings, WINDOW, np.random.default_rng(seed))
        # Every real trade is placed (only the engine's fill rules may drop
        # one later), with its own holding length, and none overlap.
        assert len(draws) == len(holdings)
        assert sorted(h for _, h in draws) == sorted(holdings)
        assert [f for f, _ in draws] == sorted(f for f, _ in draws)
        assert_no_overlap(draws)


def test_baseline_places_many_trades_without_overlap():
    frame = rising_stock()  # ~520 rows in the window
    holdings = [4] * 90  # 90 * 5 = 450 rows: a tight fit
    draws = random_entries(frame, holdings, WINDOW, np.random.default_rng(3))
    assert len(draws) == 90
    assert_no_overlap(draws)


def test_baseline_random_dates_within_test_years():
    frame = rising_stock()
    holdings = [4] * 60
    starts = set()
    for seed in range(5):
        draws = random_entries(frame, holdings, WINDOW, np.random.default_rng(seed))
        assert all(frame.loc[f, "date"] >= WINDOW for f, _ in draws)
        assert all(1 <= f and f + h <= len(frame) - 1 for f, h in draws)
        starts |= {f for f, _ in draws}
    # Spread over the window, not a fixed pattern.
    assert len(starts) > 150


def test_random_entries_cannot_run_past_the_data():
    frame = rising_stock(end=date(2023, 1, 10))  # the window has 7 rows
    draws = random_entries(frame, [3, 30], WINDOW, np.random.default_rng(0))
    # A 30-day hold cannot start and finish inside the data: dropped.
    assert [h for _, h in draws] == [3]


def test_simulate_random_keeps_holding_length(rules):
    frame = rising_stock()
    dates = list(frame["date"])
    f1 = dates.index(date(2023, 3, 1))
    draws = [(f1, 5), (f1 + 6, 3), (f1 + 10, 2)]  # back to back, no overlap
    trades = simulate_random(frame, draws, rules, data_end=DATA_END)
    assert [(t.entry_idx, t.holding_days) for t in trades] == draws


def test_simulate_random_rejects_overlapping_draws(rules):
    frame = rising_stock()
    with pytest.raises(ValueError, match="overlap"):
        simulate_random(frame, [(300, 5), (302, 3)], rules, data_end=DATA_END)


def test_simulate_random_applies_fill_rules(rules):
    frame = rising_stock(adv20=1e6)  # far too illiquid for a Rp10m position
    dates = list(frame["date"])
    f1 = dates.index(date(2023, 3, 1))
    assert simulate_random(frame, [(f1, 5)], rules, data_end=DATA_END) == []


def test_baseline_qualifies_profitable_liquid_pair(rules):
    prices = {"UP": rising_stock(), "THIN": rising_stock(adv20=1e6)}
    trades = pd.concat([oos_trades("s", "UP", 30, 2), oos_trades("s", "THIN", 30, 2)])
    out = chance_baseline(
        trades, prices, rules, repeats=3, data_end=DATA_END, first_test_year=2023
    )
    assert list(out.columns) == ["strategy", "repeat", "pairs_qualified"]
    # UP: every random trade makes money and fills. THIN: every buy is skipped
    # for liquidity, so luck cannot rescue it.
    assert out.to_dict("records") == [
        {"strategy": "s", "repeat": r, "pairs_qualified": 1} for r in range(3)
    ]


def test_baseline_excludes_open_at_end(rules):
    prices = {"UP": rising_stock()}
    trades = pd.concat(
        [
            oos_trades("s", "UP", 10, 2),
            oos_trades("s", "UP", 20, 2, reason="open_at_end"),
        ]
    )
    out = chance_baseline(
        trades, prices, rules, repeats=2, data_end=DATA_END, first_test_year=2023
    )
    assert (out["pairs_qualified"] == 0).all()  # only 10 usable trades < 15


def test_baseline_is_deterministic(rules):
    rng = np.random.default_rng(7)
    prices = {}
    parts = []
    for i, t in enumerate(["AAAA", "BBBB", "CCCC"]):
        frame = rising_stock()
        noise = rng.normal(0, 0.02, len(frame))
        for col in ("open_traded", "adj_open", "close_traded", "adj_close"):
            frame[col] = (
                frame[col] / GROWTH ** np.arange(len(frame)) * np.exp(np.cumsum(noise))
            )
        prices[t] = frame
        parts += [oos_trades("s1", t, 18, 2 + i), oos_trades("s2", t, 16, 5)]
    trades = pd.concat(parts)
    a = chance_baseline(trades, prices, rules, data_end=DATA_END, first_test_year=2023)
    b = chance_baseline(trades, prices, rules, data_end=DATA_END, first_test_year=2023)
    pd.testing.assert_frame_equal(a, b)
    assert len(a) == 2 * 20 and list(a["repeat"].unique()) == list(range(20))
    assert set(a["strategy"]) == {"s1", "s2"}


def test_baseline_window_starts_at_the_first_test_year_for_every_strategy(
    rules, monkeypatch
):
    """A strategy that only traded from 2024 still gets the run's 2023 window."""
    seen = []
    real = random_entries

    def spy(prices, holdings, window_start, rng):
        seen.append(window_start)
        return real(prices, holdings, window_start, rng)

    monkeypatch.setattr("idx_signal.backtest.baseline.random_entries", spy)
    prices = {"UP": rising_stock()}
    trades = oos_trades("late", "UP", 20, 2, year=2024)
    chance_baseline(
        trades, prices, rules, repeats=1, data_end=DATA_END, first_test_year=2023
    )
    assert seen == [date(2023, 1, 1)]


def test_a_rule_on_trial_does_not_change_the_old_rules_luck(rules):
    """All rules of a repeat share one random generator, so order matters.

    rsi_weak_market sorts before volume_spike; drawing it first would move the
    published luck range of volume_spike although its trades are the same.
    """
    rng = np.random.default_rng(1)
    frame = rising_stock()
    noise = np.exp(np.cumsum(rng.normal(0, 0.02, len(frame))))
    for column in ("open_traded", "adj_open", "close_traded", "adj_close"):
        frame[column] *= noise
    old = pd.concat(
        [
            oos_trades("ma_cross", "AAAA", 16, 5),
            oos_trades("volume_spike", "AAAA", 16, 5),
        ]
    )
    new = pd.concat([old, oos_trades("rsi_weak_market", "AAAA", 16, 5)])
    kwargs = {"repeats": 3, "data_end": DATA_END, "first_test_year": 2023}
    alone = chance_baseline(old, {"AAAA": frame}, rules, **kwargs)
    together = chance_baseline(new, {"AAAA": frame}, rules, **kwargs)
    assert set(together["strategy"]) == {"ma_cross", "volume_spike", "rsi_weak_market"}
    pd.testing.assert_frame_equal(
        alone,
        together[together["strategy"] != "rsi_weak_market"].reset_index(drop=True),
    )


# --- random_averages: the runs behind the rule gate ------------------------------

KW = {"data_end": DATA_END, "first_test_year": 2023}
FEES = (1 - 0.0025) / (1 + 0.0015)  # sell and buy


def noisy_stock(seed):
    frame = rising_stock()
    noise = np.random.default_rng(seed).normal(0, 0.02, len(frame))
    for column in ("open_traded", "adj_open", "close_traded", "adj_close"):
        frame[column] *= np.exp(np.cumsum(noise))
    return frame


def test_random_averages_of_a_steady_stock_are_its_steady_return(rules):
    # Every 5-day trade returns the same whatever its date, so both averages do.
    prices = {"UP": rising_stock(), "UP2": rising_stock()}
    trades = pd.concat([oos_trades("s", t, 20, 5) for t in prices])
    out = random_averages(trades, prices, rules, "s", repeats=3, **KW)
    assert list(out.columns) == ["mean_net", "day_mean_net"] and len(out) == 3
    expected = GROWTH**5 * FEES - 1
    assert out["mean_net"].tolist() == pytest.approx([expected] * 3, abs=1e-4)
    assert out["day_mean_net"].tolist() == pytest.approx([expected] * 3, abs=1e-4)


def test_random_averages_day_mean_weighs_days_not_trades(rules, monkeypatch):
    # Forced dates: both stocks trade on the same day and gain; AAAA trades once
    # more, alone, and loses.
    frames = {"AAAA": rising_stock(), "BBBB": rising_stock()}
    fall = frames["AAAA"]
    row = list(fall["date"]).index(date(2023, 6, 1))
    for column in ("open_traded", "adj_open", "close_traded", "adj_close"):
        fall.loc[row + 20 :, column] *= 0.9  # a 10% drop inside the second trade
    draws = {"AAAA": [(row, 5), (row + 18, 5)], "BBBB": [(row, 5)]}
    monkeypatch.setattr(
        "idx_signal.backtest.baseline.random_entries",
        lambda frame, *args: draws["AAAA" if frame is fall else "BBBB"],
    )
    trades = pd.concat([oos_trades("s", "AAAA", 2, 5), oos_trades("s", "BBBB", 1, 5)])
    out = random_averages(trades, frames, rules, "s", repeats=1, **KW).iloc[0]
    up = GROWTH**5 * FEES - 1
    down = 0.9 * GROWTH**5 * FEES - 1
    assert out["mean_net"] == pytest.approx((2 * up + down) / 3, abs=1e-4)
    assert out["day_mean_net"] == pytest.approx((up + down) / 2, abs=1e-4)


def test_random_averages_do_not_depend_on_the_other_rules(rules):
    prices = {"AAAA": noisy_stock(1), "BBBB": noisy_stock(2)}
    mine = pd.concat([oos_trades("s", t, 16, 5) for t in prices])
    others = pd.concat([oos_trades(s, "AAAA", 16, 3) for s in ("a", "z")])
    alone = random_averages(mine, prices, rules, "s", repeats=4, **KW)
    among = random_averages(
        pd.concat([others, mine]), prices, rules, "s", repeats=4, **KW
    )
    pd.testing.assert_frame_equal(alone, among)
    assert alone["mean_net"].nunique() == 4  # every run draws its own dates


def test_random_averages_leave_out_trades_still_open(rules, monkeypatch):
    frame = rising_stock()
    last = len(frame) - 1
    monkeypatch.setattr(
        "idx_signal.backtest.baseline.simulate_random",
        lambda *args, **kwargs: [
            SimpleNamespace(entry_signal_date=d, net_return=r, exit_reason=reason)
            for d, r, reason in (
                (frame["date"][last - 9], 0.01, "signal"),
                (frame["date"][last - 1], 0.50, "open_at_end"),
            )
        ],
    )
    trades = pd.concat(
        [
            oos_trades("s", "AAAA", 2, 2),
            oos_trades("s", "GONE", 1, 2, reason="open_at_end"),  # never drawn
        ]
    )
    out = random_averages(trades, {"AAAA": frame}, rules, "s", repeats=1, **KW)
    assert out.iloc[0].tolist() == pytest.approx([0.01, 0.01])


def test_random_averages_without_a_filled_trade_are_missing(rules):
    prices = {"THIN": rising_stock(adv20=1e6)}
    trades = oos_trades("s", "THIN", 20, 2)
    out = random_averages(trades, prices, rules, "s", repeats=2, **KW)
    assert len(out) == 2 and out.isna().all(axis=None)
