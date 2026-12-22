"""The rules in words must say what the real strategy classes do.

The dashboard may not import idx_signal (see common.py), so rules.py holds
copies. These tests may import it, and compare the copies with the originals.
"""

import numpy as np
import pandas as pd
import pytest

import rules
from idx_signal.backtest.strategies import STRATEGIES

ALL_PARAMS = [(name, params) for name, cls in STRATEGIES.items() for params in cls.grid]


def random_prices(days: int = 300, seed: int = 7) -> pd.DataFrame:
    """A made-up stock with enough noise for every rule to fire sometimes."""
    rng = np.random.default_rng(seed)
    close = 1000 * np.exp(np.cumsum(rng.normal(0, 0.03, days)))
    return pd.DataFrame(
        {
            "date": pd.date_range("2025-01-01", periods=days).date,
            "adj_close": close,
            "adj_high": close * (1 + rng.uniform(0, 0.02, days)),
            "adj_low": close * (1 - rng.uniform(0, 0.02, days)),
            "volume": rng.lognormal(10, 1, days),
            "has_trade": True,
            "market_weak": True,
        }
    )


def test_every_strategy_has_a_name_and_a_description():
    assert set(rules.NAMES) == set(rules.WHAT) == set(STRATEGIES)


def test_unknown_strategy_falls_back_to_its_code():
    assert rules.name("brand_new") == "brand_new"
    assert rules.exit_rule("brand_new", {}) == ""
    assert rules.why("brand_new", {}, random_prices()) == ""


@pytest.mark.parametrize("strategy", list(STRATEGIES))
def test_missing_parameters_say_nothing_instead_of_failing(strategy):
    assert rules.exit_rule(strategy, {}) == ""
    assert rules.why(strategy, {}, random_prices()) == ""
    assert rules.max_days(strategy, {}) == rules.DEFAULT_MAX_DAYS


def test_not_filled_reasons_match_the_digest():
    from idx_signal.signals.digest import NOT_FILLED_TEXT

    assert rules.NOT_FILLED == NOT_FILLED_TEXT


@pytest.mark.parametrize("strategy, params", ALL_PARAMS)
def test_exit_rule_and_time_stop_match_the_real_strategy(strategy, params):
    real = STRATEGIES[strategy](**params)
    assert rules.exit_rule(strategy, params) == real.describe_exit()
    assert rules.max_days(strategy, params) == real.time_stop()


@pytest.mark.parametrize("x", [2, 3, 4])
def test_volume_ratio_is_the_number_the_real_rule_compares(x):
    prices = random_prices()
    entries, _ = STRATEGIES["volume_spike"](x=x, h=5).signals(prices)
    assert entries.any()
    for day in range(25, len(prices)):
        seen = prices.iloc[: day + 1]
        up = seen["adj_close"].iloc[-1] > seen["adj_close"].iloc[-2]
        assert entries[day] == (rules.volume_ratio(seen) > x and up)


@pytest.mark.parametrize("n", [10, 55])
def test_breakout_margin_is_positive_exactly_when_the_real_rule_fires(n):
    prices = random_prices()
    entries, _ = STRATEGIES["donchian"](n=n, m=5).signals(prices)
    assert entries.any()
    for day in range(n, len(prices)):
        assert entries[day] == (rules.breakout_margin(prices.iloc[: day + 1], n) > 0)


def test_why_names_the_numbers():
    prices = pd.DataFrame(
        {
            "adj_close": [100.0] * 20 + [103.0],
            "adj_high": [100.0] * 20 + [104.0],
            "volume": [1000] * 20 + [4200],
        }
    )
    assert rules.why("volume_spike", {"x": 2, "h": 20}, prices) == (
        "Volume was 4.2 times its 20-day average and the price closed up."
    )
    assert rules.why("donchian", {"n": 20, "m": 5}, prices) == (
        "The close was 3.0% above the highest price of the 20 days before."
    )


def test_why_without_enough_prices_still_names_the_condition():
    short = random_prices(5)
    assert rules.why("volume_spike", {"x": 2, "h": 20}, short) == (
        "Volume was more than 2 times its 20-day average and the price closed up."
    )
    assert rules.why("donchian", {"n": 20, "m": 5}, short.iloc[0:0]) == (
        "The close was above the highest price of the 20 days before."
    )


@pytest.mark.parametrize(
    "strategy, params, words",
    [
        ("ma_cross", {"fast": 5, "slow": 20}, ["5-day", "20-day", "above"]),
        ("rsi_reversion", {"n": 14, "lower": 30, "exit": 50}, ["RSI(14)", "30"]),
        ("bollinger", {"n": 20, "k": 2.0}, ["20-day", "2.0 standard deviations"]),
        (
            "rsi_weak_market",
            {"n": 14, "lower": 20, "exit": 50},
            ["RSI(14)", "20", "IHSG was below its 200-day average"],
        ),
        (
            "volume_spike_calm",
            {"x": 2, "h": 20},
            ["20-day average", "rose no more than 10% that day"],
        ),
    ],
)
def test_why_of_the_indicator_rules_uses_the_parameters(strategy, params, words):
    text = rules.why(strategy, params, random_prices())
    assert all(word in text for word in words), text


def test_position_size_matches_the_backtest():
    from idx_signal.config import BACKTEST_POSITION_IDR

    assert rules.POSITION_IDR == BACKTEST_POSITION_IDR
