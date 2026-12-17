"""RSI mean reversion, only while the whole market is weak.

Idea: sharp falls bounce best when the whole market was falling, not just this
stock. So this is rsi_reversion with one extra condition on the buy:
IHSG closed below its 200-day average that day (the `market_weak` column, see
backtest/data.py). Exits, grid and time stop are the parent's.

The 200 days are a constant, not a grid parameter: more combinations to tune
means more room for luck.

On trial: judged by the backtest, never sent in the digest.
"""

from typing import ClassVar

import pandas as pd

from idx_signal.backtest.strategies.rsi_reversion import RSIReversion


class RSIWeakMarket(RSIReversion):
    name = "rsi_weak_market"
    on_trial: ClassVar[bool] = True

    def signals(self, prices: pd.DataFrame):
        entries, exits = super().signals(prices)
        # A frame without the column raises KeyError: never read as "not weak".
        return entries & prices["market_weak"].to_numpy(dtype=bool), exits
