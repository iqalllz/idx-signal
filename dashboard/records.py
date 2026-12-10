"""Arithmetic on a list of past trade returns. No Streamlit, no database.

Returns are fractions after fees: 0.021 means +2.1%.
"""

from collections.abc import Iterable
from dataclasses import dataclass

import pandas as pd


@dataclass(frozen=True)
class Record:
    """What a list of past trades says, including what the average hides."""

    trades: int
    won: int
    typical: float  # the median: half the trades did better, half did worse
    average: float
    worst: float
    without_best: float | None  # the average once the best trade is removed

    @property
    def rests_on_one_trade(self) -> bool:
        """A positive average that disappears without the single best trade."""
        return (
            self.average > 0
            and self.without_best is not None
            and self.without_best <= 0
        )


def summarise(returns: Iterable) -> Record | None:
    """The record of these trades, or None if there are none."""
    values = pd.Series(list(returns), dtype=float).dropna()
    if values.empty:
        return None
    count = len(values)
    without_best = None
    if count > 1:
        without_best = float((values.sum() - values.max()) / (count - 1))
    return Record(
        trades=count,
        won=int((values > 0).sum()),
        typical=float(values.median()),
        average=float(values.mean()),
        worst=float(values.min()),
        without_best=without_best,
    )


def luck_verdict(passed: int, low, high) -> str:
    """How the number of qualifying stocks compares with luck.

    `low` and `high` are the fewest and the most stocks that qualified when the
    same trades were placed on random dates. A count on the edge of that range
    still happened by luck, so it is "inside".
    """
    if passed == 0:
        return "none"
    if pd.isna(low) or pd.isna(high):
        return "unknown"
    if passed > high:
        return "above"
    return "below" if passed < low else "inside"
