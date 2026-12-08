"""Donchian channel breakout.

Idea: a close above the recent high means buyers are winning; ride it until
price falls below the recent low.

Entry: adj_close is above the highest adj_high of the previous n days.
Exit: adj_close is below the lowest adj_low of the previous m days.
"Previous" means the n (or m) rows BEFORE today, via shift(1). Including
today's own high would make a close above that high impossible. Using only
earlier rows keeps the flag knowable at today's close.

Entries are states, not one-off events: the flag fires on every day the
condition holds, so after an exit the engine can re-enter the next day while
the state still holds. Each re-entry pays fees again and counts as a new trade.

Grid (12 sets): n in 10, 20, 40, 55 (two weeks to the classic 55-day turtle
breakout), m in 5, 10, 20 (tight to loose exit).
"""

from typing import ClassVar

import pandas as pd

from idx_signal.backtest.strategies.base import Strategy, finish


class Donchian(Strategy):
    name = "donchian"
    grid: ClassVar[list[dict]] = [
        {"n": n, "m": m} for n in (10, 20, 40, 55) for m in (5, 10, 20)
    ]

    def signals(self, prices: pd.DataFrame):
        high_n = prices["adj_high"].shift(1).rolling(self.params["n"]).max()
        low_m = prices["adj_low"].shift(1).rolling(self.params["m"]).min()
        entries = prices["adj_close"] > high_n
        exits = prices["adj_close"] < low_m
        return finish(entries, exits, prices)

    def describe_exit(self) -> str:
        return (
            f"Sell when the close falls below the {self.params['m']}-day low, "
            f"or after {self.time_stop()} trading days."
        )
