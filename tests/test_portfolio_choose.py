"""Tests for the choices of the simulation: only what was known on the day counts."""

from datetime import date, timedelta

import numpy as np
import pandas as pd
import pytest

from idx_signal.backtest.walkforward import qualify
from idx_signal.portfolio.choose import (
    at_random,
    by_record,
    digest_trades,
    list_on,
    scores,
)


def trade(ticker, signal, exit_, net, strategy="ma_cross", entry=None, reason="signal"):
    return {
        "strategy": strategy,
        "ticker": ticker,
        "entry_signal_date": signal,
        "entry_date": entry or signal + timedelta(days=1),
        "exit_date": exit_,
        "exit_reason": reason,
        "net_return": net,
    }


def record(ticker, n, net, last_exit, strategy="ma_cross"):
    """n closed trades, one every second day, the last one sold on `last_exit`."""
    exits = [last_exit - timedelta(days=2 * i) for i in range(n)]
    return [trade(ticker, e - timedelta(days=2), e, net, strategy) for e in exits]


# --- the digest's list ----------------------------------------------------------


def test_list_uses_only_trades_closed_before_the_day():
    trades = pd.DataFrame(record("AAAA", 15, 0.05, date(2026, 3, 1)))
    assert list_on(trades, date(2026, 3, 1)) == set()
    assert list_on(trades, date(2026, 3, 2)) == {("ma_cross", "AAAA")}


def test_list_leaves_out_trial_rules_and_losing_rules():
    day = date(2026, 3, 1)
    trades = pd.DataFrame(
        record("AAAA", 20, 0.05, day, "rsi_weak_market")
        + record("AAAA", 20, 0.05, day, "donchian")
        + record("BBBB", 20, -0.10, day, "donchian")
    )
    assert list_on(trades, day + timedelta(days=1)) == set()


def test_list_matches_qualify():
    rng = np.random.default_rng(1)
    end = date(2026, 6, 1)
    rows = []
    for strategy in ("ma_cross", "donchian", "volume_spike_calm"):
        for ticker in ("AAAA", "BBBB", "CCCC", "DDDD"):
            for row in record(ticker, int(rng.integers(10, 25)), 0, end, strategy):
                rows.append({**row, "net_return": rng.normal(0.02, 0.1)})
    trades = pd.DataFrame(rows)
    pairs = qualify(trades)
    good = pairs[pairs["pair_qualified"] & pairs["strategy_qualified"]]
    live = good[good["strategy"] != "volume_spike_calm"]
    expected = set(zip(live["strategy"], live["ticker"], strict=True))
    assert expected  # else the comparison proves nothing
    assert list_on(trades, end + timedelta(days=1)) == expected


def test_digest_trades_follow_the_month_of_the_signal():
    # On the list from 1 February on; the loss closing in February takes it off.
    history = record("AAAA", 15, 0.05, date(2026, 1, 31))
    crash = trade("AAAA", date(2026, 2, 2), date(2026, 2, 10), -0.99)
    late = trade(
        "AAAA", date(2026, 2, 27), date(2026, 3, 9), 0.1, entry=date(2026, 3, 2)
    )
    after = trade("AAAA", date(2026, 3, 2), date(2026, 3, 9), 0.1)
    trades = pd.DataFrame([*history, crash, late, after])
    chosen, first = digest_trades(trades)
    assert list(chosen["entry_signal_date"]) == [date(2026, 2, 2), date(2026, 2, 27)]
    assert first == date(2026, 2, 1)


def test_digest_without_any_list():
    chosen, first = digest_trades(
        pd.DataFrame(record("AAAA", 5, 0.1, date(2026, 3, 1)))
    )
    assert chosen.empty
    assert first is None


# --- the score --------------------------------------------------------------------


def score_of(rows, history):
    return scores(pd.DataFrame(rows), pd.DataFrame(history)).reset_index(drop=True)


def test_score_by_hand():
    day = date(2026, 3, 1)
    # The rule's average before the day: (0.50 + 24 x 0) / 25 = 0.02.
    history = record("AAAA", 1, 0.50, date(2026, 2, 1)) + record(
        "BBBB", 24, 0.0, date(2026, 2, 1)
    )
    got = score_of([trade("AAAA", day, day, 0.9)], history)
    assert got["score"][0] == pytest.approx((0.50 + 5 * 0.02) / 6)
    assert got["earlier"][0] == 1


def test_one_lucky_trade_does_not_beat_twenty_good_ones():
    day = date(2026, 3, 1)
    history = [
        *record("AAAA", 1, 0.30, date(2026, 2, 1)),
        *record("BBBB", 20, 0.08, date(2026, 2, 1)),
        *record("CCCC", 19, -0.10, date(2026, 2, 1)),  # brings the average to 0
    ]
    got = score_of([trade("AAAA", day, day, 0), trade("BBBB", day, day, 0)], history)
    assert got["score"][0] == pytest.approx(0.30 / 6)
    assert got["score"][1] == pytest.approx(1.60 / 25)
    assert got["score"][0] < got["score"][1]


def test_score_without_history():
    first = trade("AAAA", date(2026, 1, 5), date(2026, 1, 9), 0.04)
    newcomer = trade("BBBB", date(2026, 2, 5), date(2026, 2, 9), 0.0)
    got = score_of([first, newcomer], [first, newcomer])
    assert got["score"][0] == 0
    assert got["score"][1] == pytest.approx(0.04)
    assert list(got["earlier"]) == [0, 0]


def test_open_and_same_day_trades_are_not_history():
    day = date(2026, 3, 1)
    history = [
        trade("AAAA", date(2026, 2, 1), day, 0.9),
        trade("AAAA", date(2026, 1, 1), date(2026, 2, 1), 0.9, reason="open_at_end"),
    ]
    got = score_of([trade("AAAA", day, day, 0)], history)
    assert got["score"][0] == 0
    assert got["earlier"][0] == 0


def test_two_rules_keep_separate_records():
    day = date(2026, 3, 1)
    history = record("AAAA", 5, 0.10, date(2026, 2, 1)) + record(
        "AAAA", 5, -0.10, date(2026, 2, 1), "donchian"
    )
    rows = [trade("AAAA", day, day, 0), trade("AAAA", day, day, 0, "donchian")]
    assert list(score_of(rows, history)["score"]) == pytest.approx([0.10, -0.10])


def test_scores_keep_the_index_of_the_candidates():
    rows = pd.DataFrame(record("AAAA", 3, 0.1, date(2026, 2, 1)), index=[7, 3, 5])
    assert list(scores(rows, rows).index) == [7, 3, 5]


# --- the order --------------------------------------------------------------------


def test_the_best_score_comes_first():
    assert np.argsort(by_record(pd.Series([0.1, 0.3, 0.2]), [1])).tolist() == [1, 2, 0]


def test_ties_are_random_but_repeatable():
    equal = pd.Series([0.1] * 30)
    first = by_record(equal, [1, 0])
    assert (first == by_record(equal, [1, 0])).all()
    assert (first != by_record(equal, [2, 0])).any()
    assert (np.argsort(first) != np.arange(30)).any()


def test_random_order_is_repeatable():
    assert (at_random(30, [1, 1]) == at_random(30, [1, 1])).all()
    assert (at_random(30, [1, 1]) != at_random(30, [1, 2])).any()
