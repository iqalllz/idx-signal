"""Volume spike.

Idea: a day of unusually heavy trading that closes up suggests news or big
buyers arriving; hold for a few days to catch follow-through.

Entry: volume > x * average volume of the PREVIOUS 20 days, and adj_close is
above the previous day's adj_close. The average excludes today (shift(1)) so a
spike does not inflate its own benchmark.
Exit: after h days. The strategy emits no exit flags; it asks the engine for
a time stop of h days instead (time_stop() returns h).

Entries are states, not one-off events: the flag fires on every day the
condition holds, so after an exit the engine can re-enter the next day while
the state still holds. Each re-entry pays fees again and counts as a new trade.

Padding rows (no trade, volume 0) pull the 20-day average down, so the first
day back after a suspension can look like a spike.

Grid (12 sets): x in 2, 3, 4 (clear spike to extreme), h in 3, 5, 10, 20
(short pop to the engine's full 20-day limit).
"""

from typing import ClassVar

import pandas as pd

from idx_signal.backtest.strategies.base import Strategy, finish


class VolumeSpike(Strategy):
    name = "volume_spike"
    grid: ClassVar[list[dict]] = [
        {"x": x, "h": h} for x in (2, 3, 4) for h in (3, 5, 10, 20)
    ]

    def signals(self, prices: pd.DataFrame):
        avg = prices["volume"].shift(1).rolling(20).mean()
        close = prices["adj_close"]
        entries = (prices["volume"] > self.params["x"] * avg) & (close > close.shift(1))
        exits = pd.Series(False, index=prices.index)
        return finish(entries, exits, prices)

    def time_stop(self) -> int:
        return int(self.params["h"])

    def describe_exit(self) -> str:
        # No exit signal: the time stop is the whole rule.
        return f"Sell after {self.time_stop()} trading days."
