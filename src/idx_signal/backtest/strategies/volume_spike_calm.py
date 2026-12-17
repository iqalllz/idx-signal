"""Volume spike, without the days on which the price already jumped.

Idea: buying after a jump of more than 10% is chasing. So this is volume_spike
minus the days on which adj_close rose more than 10%; a rise of exactly 10%
still counts. Exits, grid and time stop are the parent's.

The 10% is a constant, not a grid parameter: more combinations to tune means
more room for luck.

On trial: judged by the backtest, never sent in the digest.
"""

from typing import ClassVar

import pandas as pd

from idx_signal.backtest.strategies.volume_spike import VolumeSpike

MAX_RISE = 0.10


class VolumeSpikeCalm(VolumeSpike):
    name = "volume_spike_calm"
    on_trial: ClassVar[bool] = True

    def signals(self, prices: pd.DataFrame):
        entries, exits = super().signals(prices)
        close = prices["adj_close"]
        # Rounded, because 1100 / 1000 - 1 is 0.10000000000000009 in floats.
        rise = (close / close.shift(1) - 1).round(9)
        return entries & (rise <= MAX_RISE).to_numpy(dtype=bool), exits
