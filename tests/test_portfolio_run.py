"""Tests for all portfolios together: periods, settings, random picks, verdicts."""

from datetime import date, timedelta
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from idx_signal.portfolio.run import AMOUNTS, run_portfolios, verdict

FEES = SimpleNamespace(buy_fee=lambda day: 0.002)
DAYS = [date(2022, 12, 1) + timedelta(days=i) for i in range(240)]
FEW = {"repeats": 50, "other_repeats": 5}


def day(i):
    return DAYS[i]


def number(d):
    return (d - DAYS[0]).days


JAN = number(date(2023, 1, 1))  # the first day of the "since 2023" period


def frame(price=100.0, adv=1e12, closes=None):
    closes = [float(price)] * len(DAYS) if closes is None else closes
    return pd.DataFrame(
        {"date": DAYS, "adj_open": closes, "adj_close": closes, "adv20": adv}
    )


def trade(strategy, ticker, signal, exit_, net, price=100.0, reason="signal"):
    return {
        "strategy": strategy,
        "ticker": ticker,
        "entry_signal_date": day(signal),
        "entry_date": day(signal + 1),
        "entry_price": float(price),
        "exit_date": day(exit_),
        "exit_reason": reason,
        "net_return": net,
    }


IHSG = pd.DataFrame({"date": DAYS, "adj_close": [100.0] * len(DAYS)})


def busy(strategies=("ma_cross", "donchian"), seed=0, good=0.05):
    """Several signals a day: enough choice for the order to matter.

    AAAA to DDDD win on average and collect 15 trades soon, so a digest list appears.
    """
    rng = np.random.default_rng(seed)
    rows = []
    for strategy in strategies:
        for k, ticker in enumerate(["AAAA", "BBBB", "CCCC", "DDDD", "EEEE", "FFFF"]):
            for start in range(k % 3, len(DAYS) - 8, 5):
                net = rng.normal(good if k < 4 else 0.0, 0.03)
                rows.append(trade(strategy, ticker, start, start + 4, net))
    return pd.DataFrame(rows)


def prices_for(trades, **options):
    return {ticker: frame(**options) for ticker in trades["ticker"].unique()}


def run(trades, prices=None, ihsg=IHSG, **options):
    names = options.pop("strategies", sorted(trades["strategy"].unique()))
    prices = prices_for(trades) if prices is None else prices
    options = {**FEW, **options}
    return run_portfolios(trades, prices, ihsg, FEES, strategies=names, **options)


def main_row(results, portfolio, period="since_2023"):
    rows = results[
        (results["portfolio"] == portfolio)
        & (results["period"] == period)
        & results["is_main"]
    ]
    assert len(rows) == 1
    return rows.iloc[0]


def test_periods_and_settings():
    results, daily = run(busy())
    counts = results.groupby(["period", "portfolio"]).size().to_dict()
    assert counts == {
        ("since_2023", "ma_cross"): 13,
        ("since_2023", "donchian"): 13,
        ("since_digest", "digest"): 13,
        ("since_digest", "ma_cross"): 13,
        ("since_digest", "donchian"): 13,
    }
    main = results[results["is_main"]]
    assert len(main) == 5
    assert set(main["max_positions"]) == {10}
    assert set(main["max_new_per_day"]) == {2}
    assert set(main["start_balance"]) == {100_000_000}
    assert set(main["random_runs"]) == {50}
    assert set(results[results["max_positions"] == 5]["random_runs"]) == {5}
    assert set(results["start_balance"]) == set(AMOUNTS)
    assert set(daily["start_balance"]) == set(AMOUNTS)
    assert daily["date"].min() == date(2023, 1, 1)


def test_no_hindsight():
    trades = busy()
    t = day(150)
    before = run(trades)
    changed = trades[trades["entry_signal_date"] <= t].copy()
    changed.loc[changed["exit_date"] > t, "net_return"] = -0.5
    later = np.array([d > t for d in DAYS])
    prices = {
        ticker: frame(closes=np.where(later, 37.0, 100.0))
        for ticker in trades["ticker"].unique()
    }
    ihsg = IHSG.assign(adj_close=np.where(later, 5.0, 100.0))
    after = run(changed, prices, ihsg)
    old = before[1][before[1]["date"] <= t].reset_index(drop=True)
    new = after[1][after[1]["date"] <= t].reset_index(drop=True)
    assert "digest" in set(old["portfolio"])
    pd.testing.assert_frame_equal(old, new)
    assert not before[1]["best"].equals(after[1]["best"])


def test_adding_a_rule_changes_no_other_portfolio():
    trades = busy()
    one, _ = run(trades, strategies=["ma_cross"])
    two, _ = run(trades, strategies=["ma_cross", "donchian"])
    alone = one[one["portfolio"] == "ma_cross"].reset_index(drop=True)
    together = two[two["portfolio"] == "ma_cross"].reset_index(drop=True)
    pd.testing.assert_frame_equal(alone, together)


def test_same_input_same_result():
    trades = busy()
    shuffled = trades.sample(frac=1, random_state=3)
    for first, second in zip(run(trades), run(shuffled), strict=True):
        pd.testing.assert_frame_equal(first, second)


def test_equal_records_land_inside_the_random_range():
    # Each stock has one trade only: nobody has a record, so the order is by chance.
    rng = np.random.default_rng(5)
    rows = [
        trade(
            "ma_cross", f"T{i:03d}", JAN + i // 6, JAN + i // 6 + 9, rng.normal(0, 0.1)
        )
        for i in range(300)
    ]
    results, _ = run(pd.DataFrame(rows), repeats=200)
    row = main_row(results, "ma_cross")
    assert row["final_random_p5"] <= row["final_best"] <= row["final_random_p95"]
    assert row["known_share"] == 0
    assert row["verdict"] == "too little history"


def test_verdict_helps():
    rows = []
    for start in range(0, len(DAYS) - 8, 5):
        for k in range(10):
            net = 0.03 if k < 2 else -0.03
            rows.append(trade("ma_cross", f"T{k:03d}", start, start + 4, net))
    results, _ = run(pd.DataFrame(rows))
    row = main_row(results, "ma_cross")
    assert row["beaten_share"] > 0.99
    assert row["verdict"] == "helps"
    assert row["win_rate"] > 0.9


def test_verdict_needs_99_percent():
    assert verdict(beaten_share=0.99, known_share=1.0) == "no better than random"
    assert verdict(beaten_share=0.991, known_share=1.0) == "helps"
    assert verdict(beaten_share=1.0, known_share=0.49) == "too little history"
    assert verdict(beaten_share=1.0, known_share=0.5) == "helps"


def test_rule_without_trades():
    results, daily = run(busy(["ma_cross"]), strategies=["ma_cross", "rsi_reversion"])
    row = main_row(results, "rsi_reversion")
    assert row["final_best"] == row["final_random_p50"] == 100_000_000
    assert row["worst_fall_best"] == 0
    assert row["trades_taken"] == 0
    assert np.isnan(row["win_rate"])
    assert row["verdict"] == "too little history"
    assert not daily.isna().any().any()


def test_no_digest_list_ever():
    results, daily = run(busy(good=-0.05))
    assert set(results["period"]) == set(daily["period"]) == {"since_2023"}
    assert len(results) == 2 * 13


def test_ihsg_by_hand():
    closes = [100.0] * JAN + [110.0] + [88.0] * (len(DAYS) - JAN - 1)
    results, daily = run(busy(), ihsg=IHSG.assign(adj_close=closes))
    row = main_row(results, "ma_cross")
    assert row["final_ihsg"] == pytest.approx(88_000_000)
    assert row["worst_fall_ihsg"] == pytest.approx(-0.2)
    small = daily[(daily["period"] == "since_2023") & (daily["start_balance"] == 1e7)]
    assert small["ihsg"].iloc[0] == pytest.approx(11_000_000)


def test_a_missing_index_close_keeps_the_last_one():
    # The newest IHSG close can arrive a day late, on the evening of the monthly run.
    closes = [100.0] * JAN + [80.0] * (len(DAYS) - JAN - 1) + [float("nan")]
    results, daily = run(busy(), ihsg=IHSG.assign(adj_close=closes))
    row = main_row(results, "ma_cross")
    assert row["final_ihsg"] == pytest.approx(80_000_000)
    assert row["worst_fall_ihsg"] == pytest.approx(-0.2)
    assert not daily["ihsg"].isna().any()


def test_small_account_cannot_buy_an_expensive_stock():
    trades = pd.DataFrame([trade("ma_cross", "AAAA", JAN, JAN + 5, 0.1, price=16_500)])
    results, _ = run(trades, prices_for(trades, price=16_500))
    limits = (results["max_positions"] == 10) & (results["max_new_per_day"] == 2)
    taken = results[limits].set_index("start_balance")["trades_taken"]
    # A tenth of the money buys at least one lot of Rp1,650,000 from Rp25m on.
    assert taken.to_dict() == {
        10_000_000: 0,
        25_000_000: 1,
        50_000_000: 1,
        100_000_000: 1,
        250_000_000: 1,
    }


def test_amount_changes_only_the_money():
    trades = busy()
    trades["entry_price"] = 1.0
    results, _ = run(trades, prices_for(trades, price=1.0, adv=1e15))
    rows = results[
        (results["portfolio"] == "ma_cross")
        & (results["period"] == "since_2023")
        & (results["max_positions"] == 10)
        & (results["max_new_per_day"] == 2)
    ]
    growth = rows["final_best"] / rows["start_balance"]
    assert len(rows) == 5
    assert growth.to_numpy() == pytest.approx(growth.iloc[0], rel=1e-3)
    assert rows["beaten_share"].nunique() == 1


def test_shares_of_what_was_bought():
    # Five signals on one day, two are bought: 60% skipped. Four of the five close.
    rows = [
        trade("ma_cross", f"T{i:03d}", JAN, JAN + 5, 0.1 if i else -0.1)
        for i in range(5)
    ]
    results, _ = run(pd.DataFrame(rows))
    row = main_row(results, "ma_cross")
    assert row["trades_taken"] == 2
    assert row["skipped_share"] == pytest.approx(0.6)


def test_open_trades_do_not_count_as_wins():
    last = len(DAYS) - 1
    rows = [
        trade("ma_cross", "AAAA", JAN, last, 0.5, reason="open_at_end"),
        trade("ma_cross", "BBBB", JAN, JAN + 5, -0.1),
    ]
    results, _ = run(pd.DataFrame(rows))
    assert main_row(results, "ma_cross")["win_rate"] == 0


def test_a_rule_the_backtest_never_tested_is_left_out():
    # A backtest from before a rule existed has no trades of it. A flat balance would
    # read as "better than IHSG", although nothing was tested.
    trades = busy(["ma_cross"])
    results, _ = run_portfolios(trades, prices_for(trades), IHSG, FEES, **FEW)
    assert set(results["portfolio"]) == {"ma_cross", "digest"}
