"""Strategy tests: crafted series with known crossings, plus a look-ahead check."""

import numpy as np
import pandas as pd
import pytest

from idx_signal.backtest.strategies import STRATEGIES
from idx_signal.backtest.strategies.base import Strategy, finish
from idx_signal.backtest.strategies.rsi_reversion import RSIReversion
from idx_signal.backtest.strategies.rsi_weak_market import RSIWeakMarket
from idx_signal.backtest.strategies.volume_spike import VolumeSpike
from idx_signal.backtest.strategies.volume_spike_calm import VolumeSpikeCalm


def make_prices(close, volume=None, high=None, low=None, has_trade=None):
    """Frame with the columns strategies read; adj_* come from `close`."""
    close = pd.Series(close, dtype=float)
    n = len(close)
    return pd.DataFrame(
        {
            "adj_open": close,
            "adj_high": close + 1 if high is None else pd.Series(high, dtype=float),
            "adj_low": close - 1 if low is None else pd.Series(low, dtype=float),
            "adj_close": close,
            "volume": 1000.0 if volume is None else pd.Series(volume, dtype=float),
            "has_trade": True if has_trade is None else pd.Series(has_trade),
            "market_weak": True,
        },
        index=range(n),
    )


def true_rows(flags):
    return list(np.flatnonzero(flags))


def test_registry_has_five_strategies_and_two_on_trial():
    assert set(STRATEGIES) == {
        "ma_cross",
        "rsi_reversion",
        "donchian",
        "bollinger",
        "volume_spike",
        "rsi_weak_market",
        "volume_spike_calm",
    }
    on_trial = {name for name, cls in STRATEGIES.items() if cls.on_trial}
    assert on_trial == {"rsi_weak_market", "volume_spike_calm"}
    for name, cls in STRATEGIES.items():
        assert cls.name == name


def test_grid_sizes_between_10_and_20():
    for cls in STRATEGIES.values():
        assert 10 <= len(cls.grid) <= 20
        keys = {tuple(g) for g in cls.grid}
        assert len(keys) == 1  # every set has the same parameter names
        assert len({tuple(g.values()) for g in cls.grid}) == len(cls.grid)


def test_params_key_and_time_stop():
    s = STRATEGIES["ma_cross"](fast=10, slow=50)
    assert s.params_key() == "fast=10,slow=50"
    assert s.time_stop() == 20
    assert STRATEGIES["volume_spike"](x=3, h=5).time_stop() == 5


def test_ma_cross_up_then_down():
    close = [100] * 60 + [200] * 15 + [100] * 25
    entries, exits = STRATEGIES["ma_cross"](fast=5, slow=20).signals(make_prices(close))
    assert true_rows(entries) == [60]
    assert true_rows(exits) == [76]


def test_rsi_reversion_enters_on_fall_exits_on_rebound():
    close = [100 + i * 0.5 + (i % 2) for i in range(40)]  # gentle uptrend
    last = close[-1]
    close += [last - 3 * (i + 1) for i in range(10)]  # sharp fall
    bottom = close[-1]
    close += [bottom + 3 * (i + 1) for i in range(15)]  # rebound
    s = STRATEGIES["rsi_reversion"](n=7, lower=30, exit=50)
    entries, exits = s.signals(make_prices(close))
    assert len(true_rows(entries)) == 1
    assert 40 <= true_rows(entries)[0] < 50
    assert len(true_rows(exits)) == 1
    assert true_rows(exits)[0] > 50


def test_donchian_breakout_and_breakdown():
    close = [100] * 50 + [105] * 20 + [90] * 5
    s = STRATEGIES["donchian"](n=10, m=5)
    entries, exits = s.signals(make_prices(close))
    # Entry: 105 beats the previous 10 highs (101). Row 51 does not beat 106.
    assert true_rows(entries) == [50]
    # Exit: 90 is below the previous 5 lows (104). Row 71 is not below 89.
    assert true_rows(exits) == [70]


def test_bollinger_entry_below_lower_exit_above_middle():
    close = [100, 102] * 20 + [90, 101, 100]
    entries, exits = STRATEGIES["bollinger"](n=20, k=2.0).signals(make_prices(close))
    assert true_rows(entries) == [40]
    assert exits[41]
    assert not exits[40]


def test_volume_spike_needs_up_close_and_trading():
    n = 60
    close = np.full(n, 100.0)
    close[30:] += 1  # up on row 30
    close[40] = 99  # down on row 40
    close[41:] = 100
    volume = np.full(n, 1000.0)
    volume[[30, 40, 50]] = 5000
    has_trade = np.ones(n, dtype=bool)
    has_trade[50] = False
    close[50] = 101  # up, but a padding row
    s = STRATEGIES["volume_spike"](x=3, h=5)
    entries, exits = s.signals(make_prices(close, volume=volume, has_trade=has_trade))
    assert true_rows(entries) == [30]
    assert not exits.any()


@pytest.mark.parametrize("name", sorted(STRATEGIES))
def test_warmup_rows_are_false(name):
    rng = np.random.default_rng(1)
    close = 100 + np.cumsum(rng.normal(0, 1, 300))
    strategy = STRATEGIES[name](**STRATEGIES[name].grid[-1])
    entries, exits = strategy.signals(make_prices(close))
    assert entries.dtype == bool and exits.dtype == bool
    assert len(entries) == len(exits) == 300
    assert not entries[:5].any() and not exits[:5].any()


def look_ahead_mismatches(strategy, prices, first_cut=30):
    """Cut points k where flags on rows 0..k change when later rows are dropped."""
    full_entries, full_exits = strategy.signals(prices)
    bad = []
    for k in range(first_cut, len(prices)):
        entries, exits = strategy.signals(prices.iloc[: k + 1])
        if not (
            np.array_equal(entries, full_entries[: k + 1])
            and np.array_equal(exits, full_exits[: k + 1])
        ):
            bad.append(k)
    return bad


def random_walk_prices(seed=42, n=400):
    rng = np.random.default_rng(seed)
    close = 1000 * np.exp(np.cumsum(rng.normal(0, 0.03, n)))
    spread = rng.uniform(0.0, 0.02, n)
    return make_prices(
        close,
        volume=rng.lognormal(10, 0.8, n),
        high=close * (1 + spread),
        low=close * (1 - spread),
        has_trade=rng.random(n) > 0.05,
    )


@pytest.mark.parametrize("name", sorted(STRATEGIES))
def test_no_look_ahead(name):
    """Flags on rows 0..k must not change when rows after k are removed.

    Every cut point is checked, so even a one-row shift(-1) is caught.
    """
    prices = random_walk_prices()
    cls = STRATEGIES[name]
    for params in (cls.grid[0], cls.grid[-1]):
        assert look_ahead_mismatches(cls(**params), prices) == []


class LeakyDonchian(Strategy):
    """Deliberately peeks at tomorrow's close; the guard must catch it."""

    name = "leaky"

    def signals(self, prices):
        high_n = prices["adj_high"].shift(1).rolling(10).max()
        entries = prices["adj_close"].shift(-1) > high_n
        return finish(entries, pd.Series(False, index=prices.index), prices)


def test_look_ahead_guard_detects_leak():
    assert look_ahead_mismatches(LeakyDonchian(), random_walk_prices()) != []


def test_ma_cross_exit_after_exact_tie():
    # fast=1, slow=2: row 10 above, row 11 exactly equal, row 12 below.
    close = [100] * 10 + [110, 110, 100] + [100] * 5
    entries, exits = STRATEGIES["ma_cross"](fast=1, slow=2).signals(make_prices(close))
    assert true_rows(entries) == [10]
    assert true_rows(exits) == [12]


def test_params_key_uses_grid_order_and_validates_names():
    assert STRATEGIES["ma_cross"](slow=50, fast=10).params_key() == "fast=10,slow=50"
    with pytest.raises(ValueError):
        STRATEGIES["ma_cross"](fast=10)
    with pytest.raises(ValueError):
        STRATEGIES["ma_cross"](fast=10, slow=50, extra=1)


def test_every_strategy_describes_its_exit():
    for cls in STRATEGIES.values():
        text = cls(**cls.grid[0]).describe_exit()
        assert text.endswith("trading days.")


def test_describe_exit_uses_the_real_parameters():
    ma = STRATEGIES["ma_cross"](fast=10, slow=50).describe_exit()
    assert ma == (
        "Sell when the 10-day MA crosses below the 50-day MA, or after 20 trading days."
    )
    spike = STRATEGIES["volume_spike"](x=3, h=5).describe_exit()
    assert spike == "Sell after 5 trading days."


def test_rsi_weak_market_keeps_only_weak_days():
    prices = random_walk_prices()
    prices["market_weak"] = np.arange(len(prices)) % 2 == 0
    removed = 0
    for params in RSIReversion.grid:
        entries, exits = RSIReversion(**params).signals(prices)
        weak_entries, weak_exits = RSIWeakMarket(**params).signals(prices)
        assert np.array_equal(weak_entries, entries & prices["market_weak"].to_numpy())
        assert np.array_equal(weak_exits, exits)
        removed += entries.sum() - weak_entries.sum()
    assert removed > 0


def test_rsi_weak_market_without_the_flag_is_an_error():
    prices = random_walk_prices().drop(columns="market_weak")
    with pytest.raises(KeyError):
        RSIWeakMarket(**RSIWeakMarket.grid[0]).signals(prices)


@pytest.mark.parametrize(
    ("close", "fires"), [(1100, True), (1101, False), (1010, True)]
)
def test_volume_spike_calm_skips_days_up_more_than_ten_percent(close, fires):
    # 1100 / 1000 - 1 is 0.10000000000000009 in floats: still exactly 10%.
    closes = np.r_[np.full(30, 1000.0), close]
    volume = np.r_[np.full(30, 1000.0), 9000.0]
    prices = make_prices(closes, volume=volume)
    assert VolumeSpike(x=2, h=20).signals(prices)[0][-1]
    assert VolumeSpikeCalm(x=2, h=20).signals(prices)[0][-1] == fires


@pytest.mark.parametrize(
    ("new", "old"), [(RSIWeakMarket, RSIReversion), (VolumeSpikeCalm, VolumeSpike)]
)
def test_new_rules_share_their_parents_grid_and_exit(new, old):
    assert new.grid == old.grid
    assert new.on_trial and not old.on_trial
    for params in new.grid:
        assert new(**params).time_stop() == old(**params).time_stop()
        assert new(**params).describe_exit() == old(**params).describe_exit()
