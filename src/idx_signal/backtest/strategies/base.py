"""Base class shared by all backtest strategies.

A strategy turns one stock's price frame into two boolean arrays, `entries`
and `exits`, with one value per row. A True on row t means "the rule fired on
day t's close"; the engine then trades at day t+1's open. So a flag on row t
may use data from rows 0..t only, never later rows. Every strategy is tested
for this by cutting the frame short and checking the flags do not change.

Strategies only emit raw flags. The engine applies the one-open-position rule
and the 20-day time stop. Indicators use the adjusted prices (adj_*) and
volume, never the traded prices, so splits do not create fake signals.
"""

from typing import ClassVar

import numpy as np
import pandas as pd

DEFAULT_TIME_STOP = 20


class Strategy:
    name: str = ""
    grid: ClassVar[list[dict]] = []
    # True for a rule that is only being tried out: it is backtested like any
    # other, but build_snapshot leaves it out, so it never sends a signal.
    on_trial: ClassVar[bool] = False

    def __init__(self, **params):
        if self.grid and set(params) != set(self.grid[0]):
            raise ValueError(
                f"{self.name}: expected parameters {sorted(self.grid[0])}, "
                f"got {sorted(params)}"
            )
        self.params = params

    def signals(self, prices: pd.DataFrame) -> tuple[np.ndarray, np.ndarray]:
        raise NotImplementedError

    def time_stop(self) -> int:
        return DEFAULT_TIME_STOP

    def describe_exit(self) -> str:
        """One sentence for the digest: the exit rule with its real numbers."""
        raise NotImplementedError

    def params_key(self) -> str:
        """Stable, readable id such as "fast=10,slow=50" (keys in the grid's order, not argument order)."""
        keys = list(self.grid[0]) if self.grid else list(self.params)
        return ",".join(f"{k}={self.params[k]}" for k in keys)


def finish(entries: pd.Series, exits: pd.Series, prices: pd.DataFrame):
    """Turn raw boolean Series into arrays the engine can use.

    NaN comparisons are already False in pandas, so indicator warm-up rows give
    False flags. Entries on padding rows (no trade that day) are removed: a
    buy could not be filled there anyway, and the signal comes from a carried
    forward price, not a real one.
    """
    entries = entries.fillna(False).to_numpy(dtype=bool)
    exits = exits.fillna(False).to_numpy(dtype=bool)
    entries = entries & prices["has_trade"].fillna(False).to_numpy(dtype=bool)
    return entries, exits
