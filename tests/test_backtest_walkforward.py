"""Walk-forward tests on synthetic stocks (Dec 2021 -> Jun 2025) and toy strategies.

The toy strategies fire on fixed rows (independent of prices), so any change in
tuning results can only come from the prices the engine fills at.
"""

from dataclasses import asdict
from datetime import date
from typing import ClassVar

import numpy as np
import pandas as pd
import pytest

from idx_signal.backtest.engine import SkipCounts, simulate
from idx_signal.backtest.rules import Rules
from idx_signal.backtest.strategies import STRATEGIES
from idx_signal.backtest.strategies.base import Strategy
from idx_signal.backtest.walkforward import (
    Fold,
    TuneStats,
    _out_of_sample,
    choose_params,
    first_test_year,
    folds,
    qualify,
    run_walkforward,
    skips_by_signal_year,
    tuning_trades,
)

FIRST = date(2021, 12, 1)
LAST = date(2025, 6, 30)


@pytest.fixture(scope="module")
def rules():
    return Rules.load()


def make_stock(seed, start=FIRST, end=LAST, drift=0.0005):
    """Random-walk stock around Rp1,000 with plenty of liquidity."""
    dates = pd.bdate_range(start, end).date
    n = len(dates)
    rng = np.random.default_rng(seed)
    close = 1000 * np.exp(np.cumsum(rng.normal(drift, 0.01, n)))
    open_ = close * (1 + rng.normal(0, 0.002, n))
    return pd.DataFrame(
        {
            "date": dates,
            "trading_day_index": range(n),
            "open_traded": open_,
            "close_traded": close,
            "adj_open": open_,
            "adj_high": np.maximum(open_, close),
            "adj_low": np.minimum(open_, close),
            "adj_close": close,
            "volume": 1e6,
            "value_traded": 1e12,
            "has_trade": True,
            "split_factor_after": 1.0,
            "adv20": 1e12,
        }
    )


class EveryN(Strategy):
    """Enter every `period` rows, exit 5 rows later."""

    name = "every_n"
    grid: ClassVar[list[dict]] = [{"period": 20}, {"period": 14}]

    def signals(self, prices):
        idx = np.arange(len(prices))
        p = self.params["period"]
        return idx % p == 0, idx % p == 5


class Offset(Strategy):
    """Enter every 15 rows at an offset; no exit signal, so the time stop sells."""

    name = "offset"
    grid: ClassVar[list[dict]] = [{"offset": 3}, {"offset": 9}]

    def signals(self, prices):
        idx = np.arange(len(prices))
        return idx % 15 == self.params["offset"], np.zeros(len(prices), dtype=bool)

    def time_stop(self):
        return 8


class Rare(Strategy):
    """Fires once per stock: never reaches 30 tuning trades."""

    name = "rare"
    grid: ClassVar[list[dict]] = [{"row": 300}, {"row": 310}]

    def signals(self, prices):
        e = np.zeros(len(prices), dtype=bool)
        e[self.params["row"]] = True
        return e, np.zeros(len(prices), dtype=bool)


TOY = {cls.name: cls for cls in (EveryN, Offset, Rare)}


def companies_for(tickers):
    return pd.DataFrame(
        {
            "ticker": tickers,
            "board": "Utama",
            "is_delisted": False,
            "has_prices": True,
            "board_history_unknown": False,
        }
    )


@pytest.fixture(scope="module")
def prices():
    return {t: make_stock(i) for i, t in enumerate(["AAAA", "BBBB", "CCCC"])}


@pytest.fixture(scope="module")
def result(prices, rules):
    return run_walkforward(
        prices, companies_for(list(prices)), rules, TOY, data_end=LAST
    )


def test_folds_from_data_range():
    fs = folds(FIRST, LAST)
    assert [f.name for f in fs] == ["2023", "2024", "2025", "live"]
    f2024 = fs[1]
    assert f2024 == Fold(
        "2024", FIRST, date(2023, 12, 31), date(2024, 1, 1), date(2024, 12, 31)
    )
    assert fs[2].test_end == LAST  # 2025 is only year to date
    assert fs[3] == Fold("live", FIRST, LAST, None, None)


def test_folds_skip_years_without_data():
    assert [f.name for f in folds(FIRST, date(2023, 3, 1))] == ["2023", "live"]
    assert [f.name for f in folds(FIRST, date(2022, 11, 30))] == ["live"]


def test_tuning_trade_force_closed_at_fold_end(rules):
    stock = make_stock(1, end=date(2024, 3, 29))
    dates = list(stock["date"])
    s = dates.index(date(2023, 12, 27))  # signal Wed; buy Thu 28th
    entries = np.zeros(len(stock), dtype=bool)
    entries[s] = True
    entries[dates.index(date(2023, 12, 29))] = True  # fill would be in 2024
    exits = np.zeros(len(stock), dtype=bool)
    fold = next(f for f in folds(FIRST, date(2024, 3, 29)) if f.name == "2024")
    trades = tuning_trades(
        stock, entries, exits, rules, fold, time_stop=20, data_end=date(2024, 3, 29)
    )
    (t,) = trades  # the 29 Dec signal cannot fill inside the tune window
    assert t.entry_date == date(2023, 12, 28)
    assert t.exit_reason == "fold_end"
    assert t.exit_date == date(2023, 12, 29)  # last close before the boundary
    assert t.exit_price == stock.loc[dates.index(date(2023, 12, 29)), "close_traded"]


def test_tuning_never_uses_test_year_prices(prices, rules, result):
    # Wreck every price from 2024 on: a crash, then a rally, both huge.
    changed = {}
    for ticker, frame in prices.items():
        f = frame.copy()
        later = f["date"] >= date(2024, 1, 1)
        factor = np.where(np.arange(len(f)) % 2 == 0, 0.8, 1.3)[later]
        for col in (
            "open_traded",
            "close_traded",
            "adj_open",
            "adj_high",
            "adj_low",
            "adj_close",
        ):
            f.loc[later, col] = f.loc[later, col] * factor
        f.loc[later, "adv20"] = 1e11
        changed[ticker] = f
    again = run_walkforward(
        changed, companies_for(list(changed)), rules, TOY, data_end=LAST
    )
    key = ["strategy", "fold"]
    before = result.fold_params.set_index(key).sort_index()
    after = again.fold_params.set_index(key).sort_index()
    for fold in ("2023", "2024"):
        pd.testing.assert_frame_equal(
            before.xs(fold, level="fold"), after.xs(fold, level="fold")
        )
    # Sanity: the change is visible to folds that may use 2024 prices.
    assert not before.xs("2025", level="fold").equals(after.xs("2025", level="fold"))


def test_choose_params_eligibility_needs_30_trades():
    stats = [TuneStats("a", 29, 0.05), TuneStats("b", 30, 0.01)]
    chosen, eligible = choose_params(stats)
    assert chosen.params_key == "b" and eligible == 1
    assert choose_params([TuneStats("a", 29, 0.05)]) == (None, 0)


def test_choose_params_tie_prefers_more_trades():
    stats = [
        TuneStats("a", 40, 0.02),
        TuneStats("b", 50, 0.02),
        TuneStats("c", 60, 0.01),
    ]
    chosen, eligible = choose_params(stats)
    assert chosen.params_key == "b" and eligible == 3


def test_no_eligible_set_gives_no_oos_trades(result):
    fp = result.fold_params[result.fold_params.strategy == "rare"]
    assert len(fp) == 4  # 2023, 2024, 2025, live
    assert fp["params_key"].isna().all()
    assert (fp["sets_tried"] == 2).all() and (fp["sets_eligible"] == 0).all()
    assert (result.trades.strategy != "rare").all()
    assert (result.skips.strategy != "rare").all()


def test_fold_params_columns_and_live_row(result):
    fp = result.fold_params
    assert list(fp.columns) == [
        "strategy",
        "fold",
        "params_key",
        "sets_tried",
        "sets_eligible",
        "tune_trades",
        "tune_mean_net",
    ]
    live = fp[(fp.strategy == "every_n") & (fp.fold == "live")].iloc[0]
    assert live.params_key in ("period=20", "period=14")
    assert live.tune_trades >= 30


def test_oos_trades_assigned_by_entry_year(prices, rules, result):
    trades = result.trades
    assert len(trades) > 0
    assert set(trades.fold) <= {"2023", "2024", "2025"}
    assert (trades.fold == trades.entry_date.map(lambda d: str(d.year))).all()
    # Each fold's trades are exactly the full-history simulation of the set
    # chosen for that fold, restricted to entries in that year.
    fp = result.fold_params.set_index(["strategy", "fold"])
    for (strategy, fold), got in trades.groupby(["strategy", "fold"]):
        key = fp.loc[(strategy, fold), "params_key"]
        assert (got.params_key == key).all()
        cls = TOY[strategy]
        params = next(p for p in cls.grid if cls(**p).params_key() == key)
        strat = cls(**params)
        expected = []
        for ticker, frame in prices.items():
            e, x = strat.signals(frame)
            ts, _ = simulate(
                frame, e, x, rules, time_stop=strat.time_stop(), data_end=LAST,
                ticker=ticker,
            )  # fmt: skip
            expected += [asdict(t) for t in ts if str(t.entry_date.year) == fold]
        cols = list(expected[0])
        got_rows = got[cols].sort_values(["ticker", "entry_idx"]).to_dict("records")
        exp_rows = (
            pd.DataFrame(expected)
            .sort_values(["ticker", "entry_idx"])
            .to_dict("records")
        )
        assert got_rows == exp_rows


def test_trades_frame_columns(result):
    assert list(result.trades.columns[:3]) == ["strategy", "fold", "params_key"]
    assert {"ticker", "entry_date", "net_return", "exit_reason"} <= set(
        result.trades.columns
    )


def test_skips_attributed_by_signal_year(rules):
    stock = make_stock(2, start=date(2022, 11, 1), end=date(2024, 2, 29))
    dates = list(stock["date"])
    n = len(stock)
    entries = np.zeros(n, dtype=bool)
    # 1) Signal on 2023's last row; its fill row (in 2024) has no trade:
    #    the skip belongs to 2023, the signal's year.
    s1 = dates.index(date(2023, 12, 29))
    entries[s1] = True
    stock.loc[s1 + 1, "has_trade"] = False
    # 2) Signal in late Feb 2024 whose fill opens at ARA: a 2024 skip.
    s2 = dates.index(date(2024, 2, 20))
    entries[s2] = True
    stock.loc[s2 + 1, ["open_traded", "adj_open"]] = stock.loc[s2, "close_traded"] * 1.3
    # 3) A filled trade in Jan 2024 (time stop 20) whose hold covers a signal
    #    whose fill day has no trade: ignored while holding, never counted.
    s3 = dates.index(date(2024, 1, 10))
    entries[s3] = True
    entries[s3 + 3] = True
    stock.loc[s3 + 4, "has_trade"] = False
    exits = np.zeros(n, dtype=bool)
    by_year = skips_by_signal_year(
        stock, entries, exits, rules, [2023, 2024], time_stop=20, data_end=dates[-1]
    )
    assert by_year[2023] == SkipCounts(no_trade_day=1)
    assert by_year[2024] == SkipCounts(ara_no_fill=1)
    _, total = simulate(stock, entries, exits, rules, data_end=dates[-1])
    assert by_year[2023] + by_year[2024] == total


def test_skips_never_negative_when_hold_spans_new_year(rules):
    # Review repro: a hold from Dec 2023 into Jan 2024 ignores a 29 Dec signal;
    # the first row of 2024 has no trade. Nothing is skipped in the full run,
    # so nothing may be attributed to either year (and never a negative count).
    stock = make_stock(2, start=date(2022, 11, 1), end=date(2024, 6, 28))
    dates = list(stock["date"])
    n = len(stock)
    entries = np.zeros(n, dtype=bool)
    entries[dates.index(date(2023, 12, 20))] = True  # held across year end
    entries[dates.index(date(2023, 12, 29))] = True  # ignored while holding
    stock.loc[dates.index(date(2024, 1, 1)), "has_trade"] = False
    exits = np.zeros(n, dtype=bool)
    by_year = skips_by_signal_year(
        stock, entries, exits, rules, [2023, 2024], time_stop=20, data_end=dates[-1]
    )
    _, total = simulate(stock, entries, exits, rules, data_end=dates[-1])
    assert total == SkipCounts()
    assert by_year == {2023: SkipCounts(), 2024: SkipCounts()}
    for counts in by_year.values():
        assert all(v >= 0 for v in asdict(counts).values())


def test_skips_frame_per_strategy_ticker_fold(result, prices):
    sk = result.skips
    assert list(sk.columns) == [
        "strategy",
        "ticker",
        "fold",
        "ara_no_fill",
        "liquidity",
        "zero_lots",
        "no_trade_day",
        "overlap",
    ]
    every = sk[sk.strategy == "every_n"]
    assert len(every) == len(prices) * 3  # 3 test folds
    # Liquid, trading every day, no limit moves: nothing is skipped.
    assert (
        (every[["ara_no_fill", "liquidity", "zero_lots", "no_trade_day"]] == 0)
        .all()
        .all()
    )


def test_qualify_thresholds_and_excludes_open_at_end():
    rows = []

    def add(strategy, ticker, nets, reason="signal"):
        for v in nets:
            rows.append(
                {
                    "strategy": strategy,
                    "ticker": ticker,
                    "net_return": v,
                    "exit_reason": reason,
                }
            )

    add("s1", "A", [0.01] * 15)  # 15 trades, mean > 0 -> qualifies
    add("s1", "B", [0.05] * 14)  # too few
    add("s1", "C", [-0.001] * 15)  # mean < 0 ...
    add("s1", "C", [0.9], reason="open_at_end")  # ... and this does not count
    add("s1", "D", [0.0] * 20)  # mean exactly 0 is not > 0
    add("s2", "A", [-0.01] * 20)
    add("s2", "B", [0.02] * 5)
    add("s2", "Z", [0.5], reason="open_at_end")  # only open_at_end: no row
    q = qualify(pd.DataFrame(rows)).set_index(["strategy", "ticker"])
    assert list(q.columns) == [
        "trades",
        "mean_net",
        "pair_qualified",
        "strategy_qualified",
    ]
    assert ("s2", "Z") not in q.index
    assert q.loc[("s1", "C"), "trades"] == 15
    assert q.loc[("s1", "C"), "mean_net"] == pytest.approx(-0.001)
    assert q["pair_qualified"].to_dict() == {
        ("s1", "A"): True,
        ("s1", "B"): False,
        ("s1", "C"): False,
        ("s1", "D"): False,
        ("s2", "A"): False,
        ("s2", "B"): False,
    }
    # s1 pooled: (15*0.01 + 14*0.05 - 15*0.001) / 64 > 0; s2: (-0.2 + 0.1) / 25 < 0
    assert q.loc["s1", "strategy_qualified"].all()
    assert not q.loc["s2", "strategy_qualified"].any()


def test_index_never_traded_and_coverage(rules):
    prices = {
        "AAAA": make_stock(0),
        "BBBB": make_stock(1, end=date(2024, 6, 28)),  # delisted mid-2024
        "IHSG": make_stock(9),  # the index must never be traded
    }
    companies = pd.DataFrame(
        {
            "ticker": ["AAAA", "BBBB", "CCCC", "DDDD"],
            "board": ["Akselerasi", "Utama", "Utama", "Pengembangan"],
            "is_delisted": [False, True, True, False],
            "has_prices": [True, True, False, False],
            "board_history_unknown": [True, False, False, False],
        }
    )
    res = run_walkforward(prices, companies, rules, TOY, data_end=LAST)
    assert "IHSG" not in set(res.trades.ticker)
    assert "IHSG" not in set(res.skips.ticker)
    assert res.coverage == {
        "stocks_tested": 2,
        "delisted_included": 1,
        "delisted_without_prices": 1,
        "board_history_unknown": 1,
    }
    # The delisted stock's position open at its last day is forced out.
    b = res.trades[res.trades.ticker == "BBBB"]
    assert "open_at_end" not in set(b.exit_reason)


def test_timestamp_dates_and_data_end_are_accepted(prices, rules, result):
    # load_prices returns datetime.date; this guards against a caller passing
    # DuckDB's datetime64 dates or a pandas Timestamp data_end directly.
    as_ts = {
        t: f.assign(date=pd.to_datetime(f["date"]).astype("datetime64[us]"))
        for t, f in prices.items()
    }
    again = run_walkforward(
        as_ts, companies_for(list(as_ts)), rules, TOY, data_end=pd.Timestamp(LAST)
    )
    pd.testing.assert_frame_equal(again.fold_params, result.fold_params)
    pd.testing.assert_frame_equal(again.trades, result.trades)


class Pick(Strategy):
    """Enter on fixed rows only; the time stop (10 rows) sells."""

    name = "pick"
    grid: ClassVar[list[dict]] = [{"row": 0}, {"row": 0}]  # rows set per test

    def time_stop(self):
        return 10


def test_oos_drops_and_counts_trade_open_across_new_year(rules):
    """Set A (2023) holds a trade over New Year; set B (2024) enters on 2 Jan."""
    dates = list(pd.bdate_range("2023-12-01", "2024-02-29").date)
    stock = make_stock(0, start=dates[0], end=dates[-1])
    assert list(stock["date"]) == dates
    row_dec = dates.index(date(2023, 12, 27))  # signal; fills 28 Dec, held 10 rows
    row_jan = dates.index(date(2024, 1, 2))  # signal; fills 3 Jan: overlaps
    row_feb = dates.index(date(2024, 2, 12))  # signal; fills later: no overlap

    def flags(*rows):
        e = np.zeros(len(stock), dtype=bool)
        e[list(rows)] = True
        return e, np.zeros(len(stock), dtype=bool)

    sets = [Pick(row=row_dec), Pick(row=row_jan)]
    signals = {(0, "AAAA"): flags(row_dec), (1, "AAAA"): flags(row_jan, row_feb)}
    # Tuning is not under test here; build the two test folds by hand.
    folds_ = [
        Fold(
            "2023", dates[0], date(2022, 12, 31), date(2023, 1, 1), date(2023, 12, 31)
        ),
        Fold(
            "2024", dates[0], date(2023, 12, 31), date(2024, 1, 1), date(2024, 12, 31)
        ),
    ]
    trades, skips = _out_of_sample(
        "pick",
        sets,
        signals,
        {"AAAA": stock},
        rules,
        folds_,
        {"2023": 0, "2024": 1},
        dates[-1],
    )
    kept = [(r["fold"], r["entry_date"]) for r in trades]
    assert kept == [("2023", date(2023, 12, 28)), ("2024", date(2024, 2, 13))]
    by_fold = {r["fold"]: r["overlap"] for r in skips}
    assert by_fold == {"2023": 0, "2024": 1}
    # The kept trades never overlap.
    assert trades[0]["exit_date"] < trades[1]["entry_date"]


def test_oos_overlap_is_zero_when_the_chosen_set_never_changes(result):
    assert (result.skips["overlap"] == 0).all()


def test_first_test_year_ignores_live_and_has_a_default():
    fp = pd.DataFrame({"fold": ["2024", "2023", "live", "2025"]})
    assert first_test_year(fp, default=1999) == 2023
    assert first_test_year(pd.DataFrame({"fold": ["live"]}), default=2026) == 2026


def test_new_rules_do_not_change_the_old_rules_trades(rules):
    prices = {}
    for i in range(3):
        frame = make_stock(seed=i)
        volume = np.random.default_rng(i).lognormal(13, 1, len(frame))
        weak = np.arange(len(frame)) % 100 < 50
        prices[f"T{i}"] = frame.assign(volume=volume, market_weak=weak)
    companies = pd.DataFrame(
        {"ticker": list(prices), "is_delisted": False, "board_history_unknown": False}
    )
    old = {name: cls for name, cls in STRATEGIES.items() if not cls.on_trial}
    alone = run_walkforward(prices, companies, rules, old, data_end=LAST).trades
    together = run_walkforward(prices, companies, rules, data_end=LAST).trades
    assert "volume_spike_calm" in set(together["strategy"])  # they did run
    pd.testing.assert_frame_equal(
        alone, together[together["strategy"].isin(old)].reset_index(drop=True)
    )
