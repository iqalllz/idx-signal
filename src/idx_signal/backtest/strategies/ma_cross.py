"""Moving-average cross.

Idea: when a short-term average price rises above a long-term one, the stock
has started to trend up; follow it until the trend turns back.

Entry: the fast simple moving average of adj_close crosses ABOVE the slow one
(fast > slow today, fast <= slow yesterday).
Exit: fast crosses BELOW slow. (Plus the engine's 20-day time stop.)
Each average includes today's close, which is known at today's close.

Grid (12 sets): fast 5-20 days and slow 20-100 days. Short fast values react
quickly, long slow values filter noise; slow 200 is left out because it eats
most of the 2021 warm-up.
"""

from typing import ClassVar

import pandas as pd

from idx_signal.backtest.strategies.base import Strategy, finish


class MACross(Strategy):
    name = "ma_cross"
    grid: ClassVar[list[dict]] = [
        {"fast": f, "slow": s}
        for f, s in [
            (5, 20), (5, 30), (5, 50), (5, 100),
            (10, 20), (10, 30), (10, 50), (10, 100),
            (15, 50), (20, 50), (20, 100), (15, 100),
        ]
    ]  # fmt: skip

    def signals(self, prices: pd.DataFrame):
        close = prices["adj_close"]
        fast = close.rolling(self.params["fast"]).mean()
        slow = close.rolling(self.params["slow"]).mean()
        above = fast > slow
        below = fast < slow
        # "Yesterday" is shift(1) = row t-1, a past row. NaN compares False.
        entries = above & ~above.shift(1, fill_value=True)
        entries &= fast.shift(1).notna() & slow.shift(1).notna()
        # Symmetric with entry: "not below yesterday" includes an exact tie,
        # so above -> equal -> below still flags the exit.
        exits = below & ~below.shift(1, fill_value=True)
        exits &= fast.shift(1).notna() & slow.shift(1).notna()
        return finish(entries, exits, prices)

    def describe_exit(self) -> str:
        fast, slow = self.params["fast"], self.params["slow"]
        return (
            f"Sell when the {fast}-day MA crosses below the {slow}-day MA, "
            f"or after {self.time_stop()} trading days."
        )
