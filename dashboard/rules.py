"""The strategies in plain words: what each looks for, why it fired, how it exits.

The real rules live in the pipeline (src/idx_signal/backtest/strategies/). The
dashboard must not import that package (it pulls in dbt and Dagster), so the
sentences here are copies. tests/dashboard/test_rules.py compares them with the
real classes for every parameter set, so they cannot drift apart unnoticed.

Nothing here decides a signal. The pipeline already did; this explains it.
"""

import pandas as pd

# Code name (used in the digest, the URL and the tables) -> name on the pages.
NAMES = {
    "volume_spike": "Volume spike",
    "donchian": "Breakout",
    "ma_cross": "Trend cross",
    "rsi_reversion": "Oversold bounce",
    "bollinger": "Band bounce",
    "rsi_weak_market": "Oversold bounce, weak market",
    "volume_spike_calm": "Volume spike, calm day",
}

# The simulation also follows all rules together, as the digest sends them.
DIGEST_NAME = "The digest"

WHAT = {
    "volume_spike": "Buys after a day of unusually heavy trading that closes up.",
    "donchian": "Buys when the close breaks above its recent high.",
    "ma_cross": "Buys when the short-term average rises above the long-term one.",
    "rsi_reversion": "Buys after a sharp fall, expecting a bounce.",
    "bollinger": "Buys when the price is far below its recent average.",
    "rsi_weak_market": (
        "Buys after a sharp fall, but only while the whole market is weak."
    ),
    "volume_spike_calm": (
        "Buys after heavy trading that closes up, unless the price already jumped"
        " more than 10%."
    ),
}

# A rule with one extra condition on the buy -> the rule it is built on, and that
# condition in words. Everything else (when it sells, for one) is the same.
BUILT_ON = {
    "rsi_weak_market": ("rsi_reversion", "IHSG was below its 200-day average."),
    "volume_spike_calm": (
        "volume_spike",
        "The price rose no more than 10% that day.",
    ),
}

# Why a signalled buy did not happen (the digest's words; a test compares them).
NOT_FILLED = {
    "ara_no_fill": "limit up, no fill",
    "liquidity": "too illiquid at the open",
    "zero_lots": "less than one lot at the open",
    "no_trade_day": "no trading that day",
}

# Why a position was, or will be, sold.
EXIT_REASONS = {
    "signal": "its exit rule fired",
    "time_stop": "its time was up",
    "forced_exit": "the stock stopped trading",
}

# What the backtest puts into each trade, in rupiah (a test compares it).
POSITION_IDR = 10_000_000

# A position is sold after this many trading days at the latest, unless the
# rule sets its own number (volume_spike does: its parameter h).
DEFAULT_MAX_DAYS = 20

# How many earlier days the volume rule averages.
VOLUME_WINDOW = 20


def name(strategy: str) -> str:
    """The name shown on the pages; a strategy unknown here keeps its code name."""
    return NAMES.get(strategy, strategy)


def max_days(strategy: str, params: dict) -> int:
    """After how many trading days the rule sells at the latest."""
    strategy, _ = BUILT_ON.get(strategy, (strategy, ""))
    if strategy == "volume_spike" and params:
        return int(params["h"])
    return DEFAULT_MAX_DAYS


def exit_rule(strategy: str, params: dict) -> str:
    """When the rule sells, in the same words as the digest.

    Empty for a strategy unknown here, or a row without parameters.
    """
    if not params:
        return ""
    strategy, _ = BUILT_ON.get(strategy, (strategy, ""))
    if strategy == "volume_spike":
        return f"Sell after {params['h']} trading days."
    if strategy == "donchian":
        condition = f"the close falls below the {params['m']}-day low"
    elif strategy == "ma_cross":
        condition = (
            f"the {params['fast']}-day MA crosses below the {params['slow']}-day MA"
        )
    elif strategy == "rsi_reversion":
        condition = f"RSI({params['n']}) crosses above {params['exit']}"
    elif strategy == "bollinger":
        condition = f"the close rises back above the {params['n']}-day average"
    else:
        return ""
    days = max_days(strategy, params)
    return f"Sell when {condition}, or after {days} trading days."


# --- why it fired --------------------------------------------------------------
# `prices` is the stock's daily rows, oldest first, ending on the signal day.


def volume_ratio(prices: pd.DataFrame) -> float | None:
    """The last day's volume divided by the average of the 20 days before it.

    None when there are fewer than 20 earlier days, or they had no volume.
    """
    before = prices["volume"].iloc[-VOLUME_WINDOW - 1 : -1]
    if len(before) < VOLUME_WINDOW or not before.mean() > 0:
        return None
    return float(prices["volume"].iloc[-1] / before.mean())


def breakout_margin(prices: pd.DataFrame, n: int) -> float | None:
    """How far the last close is above the highest high of the n days before it.

    0.03 means 3% above. Uses the split- and dividend-adjusted prices, like the
    real rule. None when there are fewer than n earlier days.
    """
    before = prices["adj_high"].iloc[-n - 1 : -1]
    if len(before) < n or before.isna().all():
        return None
    return float(prices["adj_close"].iloc[-1] / before.max() - 1)


def why(strategy: str, params: dict, prices: pd.DataFrame) -> str:
    """One sentence: what made the rule fire on the last day of `prices`.

    Two rules come with their measured number. If it cannot be measured, or
    the prices were corrected since and no longer show the event, the sentence
    states the rule's condition instead of a number that contradicts it.
    Empty for a strategy unknown here, or a row without parameters.
    """
    if not params:
        return ""
    if strategy in BUILT_ON:
        parent, condition = BUILT_ON[strategy]
        return f"{why(parent, params, prices)} {condition}"
    if strategy == "volume_spike":
        ratio = volume_ratio(prices)
        if ratio is None or ratio <= params["x"]:
            amount = f"more than {params['x']} times"
        else:
            amount = f"{ratio:.1f} times"
        return f"Volume was {amount} its 20-day average and the price closed up."
    if strategy == "donchian":
        margin = breakout_margin(prices, params["n"])
        amount = "" if margin is None or margin <= 0 else f"{margin:.1%} "
        return (
            f"The close was {amount}above the highest price of the"
            f" {params['n']} days before."
        )
    if strategy == "ma_cross":
        return (
            f"The {params['fast']}-day average price rose above the"
            f" {params['slow']}-day average."
        )
    if strategy == "rsi_reversion":
        return (
            f"RSI({params['n']}), a 0 to 100 gauge of buying against selling,"
            f" fell below {params['lower']}."
        )
    if strategy == "bollinger":
        return (
            f"The close was more than {params['k']} standard deviations below its"
            f" {params['n']}-day average."
        )
    return ""
