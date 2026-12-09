"""Bollinger band mean reversion.

Idea: a close far below its recent average is stretched; it tends to snap
back toward the average.

Bands: middle = n-day simple average of adj_close (including today),
lower = middle - k * standard deviation over the same n days (sample std).
Entry: adj_close is below the lower band.
Exit: adj_close is back above the middle band.

Entries are states, not one-off events: the flag fires on every day the
condition holds, so after an exit the engine can re-enter the next day while
the state still holds. Each re-entry pays fees again and counts as a new trade.

Grid (12 sets): n in 10, 20, 30, 50; k in 1.5, 2.0, 2.5. k 2 is the textbook
value; 1.5 trades often, 2.5 rarely; n spans two weeks to ten weeks.
"""

from typing import ClassVar

import pandas as pd

from idx_signal.backtest.strategies.base import Strategy, finish


class Bollinger(Strategy):
    name = "bollinger"
    grid: ClassVar[list[dict]] = [
        {"n": n, "k": k} for n in (10, 20, 30, 50) for k in (1.5, 2.0, 2.5)
    ]

    def signals(self, prices: pd.DataFrame):
        close = prices["adj_close"]
        roll = close.rolling(self.params["n"])
        middle = roll.mean()
        lower = middle - self.params["k"] * roll.std()
        entries = close < lower
        exits = close > middle
        return finish(entries, exits, prices)

    def describe_exit(self) -> str:
        return (
            f"Sell when the close rises back above the {self.params['n']}-day average, "
            f"or after {self.time_stop()} trading days."
        )
