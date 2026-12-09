"""RSI mean reversion.

Idea: after a sharp fall a stock is often "oversold" and bounces back toward
normal. RSI measures recent buying vs selling pressure on a 0-100 scale.

RSI uses Wilder's smoothing: average gain and average loss are exponential
averages with alpha = 1/n (pandas ewm(alpha=1/n, adjust=False)), and
RSI = 100 - 100 / (1 + avg_gain / avg_loss). It needs n price changes first.
Note: ewm(adjust=False) seeds with the first change, not Wilder's simple
average of the first n changes, so early values differ slightly from TA-Lib.
Entry: RSI crosses BELOW the lower level (today < level, yesterday >= level).
Exit: RSI crosses ABOVE the exit level (today > level, yesterday <= level).

Grid (12 sets): n in 7, 14; lower in 20, 25, 30; exit in 50, 60. Short n is
twitchy, 14 is the textbook value; lower 20-30 spans "very" to "mildly"
oversold; exit 50 takes a quick bounce, 60 waits for more.
"""

from typing import ClassVar

import pandas as pd

from idx_signal.backtest.strategies.base import Strategy, finish


def wilder_rsi(close: pd.Series, n: int) -> pd.Series:
    change = close.diff()
    gain = change.clip(lower=0)
    loss = (-change).clip(lower=0)
    # NaN in the first diff is skipped; min_periods=n waits for n real changes.
    avg_gain = gain.ewm(alpha=1 / n, adjust=False, min_periods=n).mean()
    avg_loss = loss.ewm(alpha=1 / n, adjust=False, min_periods=n).mean()
    # avg_loss == 0 gives rs = inf and RSI 100 (correct: no down days). 0/0
    # (prices have never changed) is NaN, so it never flags.
    rs = avg_gain / avg_loss
    return 100 - 100 / (1 + rs)


class RSIReversion(Strategy):
    name = "rsi_reversion"
    grid: ClassVar[list[dict]] = [
        {"n": n, "lower": lo, "exit": ex}
        for n in (7, 14)
        for lo in (20, 25, 30)
        for ex in (50, 60)
    ]

    def signals(self, prices: pd.DataFrame):
        rsi = wilder_rsi(prices["adj_close"], self.params["n"])
        prev = rsi.shift(1)
        lower, exit_level = self.params["lower"], self.params["exit"]
        entries = (rsi < lower) & (prev >= lower)
        exits = (rsi > exit_level) & (prev <= exit_level)
        return finish(entries, exits, prices)

    def describe_exit(self) -> str:
        return (
            f"Sell when RSI({self.params['n']}) crosses above {self.params['exit']}, "
            f"or after {self.time_stop()} trading days."
        )
