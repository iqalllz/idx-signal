"""Trade simulation: turn entry/exit signals into realistic IDX trades.

The engine is long only and holds one position at a time. It walks the entry
signals, not every day: find the next signal, apply the buy rules on the next
row, then search forward for the exit.

Timing (a decision on day t uses data up to t's close only):
- Entry signal on row t -> buy at row t+1's open_traded.
- Exit signal on row t -> sell at row t+1's open_traded.
- Time stop: sell at the open of row entry_idx + time_stop.
- Forced exit / end of data / end of a tuning fold: close at that row's close.

IDX realities handled here:
- Lots: shares are rounded down to whole lots of 100.
- ARA/ARB: a buy that opens at the upper limit has no sellers (dropped); a sell
  that opens at the lower limit has no buyers (retried the next traded day).
  The limits come from the previous row's close_traded.
- Liquidity: the position may not exceed a share of the 20-day average value
  traded, measured at the signal row (the last information we have).
- No-trade days: a buy is dropped, a sell waits.

Prices: lots, ticks and limits use the traded prices (what the exchange saw).
Returns use the adjusted prices, so a stock split during a hold is not a loss.
Fees use the rules in force on the day of each fill.
"""

from dataclasses import dataclass, fields
from datetime import date

import numpy as np
import pandas as pd

from idx_signal.backtest.rules import Rules
from idx_signal.config import (
    BACKTEST_MAX_ADV_SHARE,
    BACKTEST_POSITION_IDR,
    BACKTEST_TIME_STOP_DAYS,
    LOT_SIZE,
)


@dataclass
class Trade:
    ticker: str
    entry_signal_date: date
    entry_date: date
    entry_price: float  # traded price, what was paid per share
    shares: int
    # Decision day for a signal/time-stop exit; None when the exit was forced.
    exit_signal_date: date | None
    exit_date: date
    exit_price: float  # traded price
    exit_reason: str  # signal | time_stop | forced_exit | open_at_end | fold_end
    holding_days: int  # trading rows between entry and exit
    gross_return: float  # adjusted price ratio - 1, before fees
    net_return: float  # after buy and sell fees
    entry_idx: int
    exit_idx: int


@dataclass
class SkipCounts:
    """Entry signals that never became trades, by reason."""

    ara_no_fill: int = 0
    liquidity: int = 0
    zero_lots: int = 0
    no_trade_day: int = 0

    def __add__(self, other: "SkipCounts") -> "SkipCounts":
        return SkipCounts(
            *(getattr(self, f.name) + getattr(other, f.name) for f in fields(self))
        )


def simulate(
    prices: pd.DataFrame,
    entries: np.ndarray,
    exits: np.ndarray,
    rules: Rules,
    *,
    time_stop: int = BACKTEST_TIME_STOP_DAYS,
    end_idx: int | None = None,
    end_reason: str = "open_at_end",
    ticker: str = "",
    data_end: date | None = None,
) -> tuple[list[Trade], SkipCounts]:
    """Run one stock through one set of signals.

    `entries[t]` / `exits[t]` are True when the signal fires at the close of
    row t. `end_idx` (inclusive) is the last row we may use; a position still
    open there is closed at that row's close with `end_reason`.

    `data_end` is the global last trading date (e.g. the index's last date).
    A delisted stock's frame simply stops at its last trading day, so without
    it we could not tell "delisted" from "data ends here". If the stock never
    trades again and its last traded date is before `data_end`, an open
    position is closed as `forced_exit` (a real loss that must be counted),
    whatever `end_reason` says.
    """
    n = len(prices)
    last = n - 1 if end_idx is None else min(end_idx, n - 1)

    # Plain numpy arrays: the loop below indexes them thousands of times.
    dates = prices["date"].to_numpy()
    open_t = prices["open_traded"].to_numpy(dtype=float)
    close_t = prices["close_traded"].to_numpy(dtype=float)
    adj_open = prices["adj_open"].to_numpy(dtype=float)
    adj_close = prices["adj_close"].to_numpy(dtype=float)
    traded = prices["has_trade"].to_numpy(dtype=bool)
    adv20 = prices["adv20"].to_numpy(dtype=float)
    # ARA/ARB reference: the latest real close before each row. A no-trade day
    # has no close of its own, so carry the previous one forward.
    # Last row in the whole frame that traded (not just up to `last`).
    traded_rows = np.flatnonzero(traded)
    frame_last_traded = int(traded_rows[-1]) if len(traded_rows) else -1
    ref_close = prices["close_traded"].ffill().shift(1).to_numpy(dtype=float)

    signal_rows = np.flatnonzero(np.asarray(entries, dtype=bool))
    trades: list[Trade] = []
    skips = SkipCounts()
    search_from = 0  # entry signals before this row are ignored

    while True:
        # --- Next entry signal ------------------------------------------
        k = np.searchsorted(signal_rows, search_from)
        if k == len(signal_rows):
            break
        s = int(signal_rows[k])  # signal row
        f = s + 1  # fill row
        search_from = f  # if this signal is skipped, look at later ones
        if f > last:
            break  # no row left to buy on

        # --- Buy rules, cheapest check first -----------------------------
        if not traded[f]:
            skips.no_trade_day += 1  # nothing traded: no price, no fill
            continue
        if np.isnan(ref_close[f]):
            skips.no_trade_day += 1  # no earlier close: ARA cannot be computed
            continue
        entry_price = open_t[f]
        if entry_price >= rules.ara_price(ref_close[f], dates[f]):
            skips.ara_no_fill += 1  # opens at the upper limit: no sellers
            continue
        shares = int(BACKTEST_POSITION_IDR // (entry_price * LOT_SIZE)) * LOT_SIZE
        if shares == 0:
            skips.zero_lots += 1  # one lot costs more than the position
            continue
        # NaN adv20 (under 20 days of history) is treated as illiquid.
        if (
            np.isnan(adv20[s])
            or shares * entry_price > BACKTEST_MAX_ADV_SHARE * adv20[s]
        ):
            skips.liquidity += 1
            continue

        # --- Search forward for the exit ---------------------------------
        # `wanting` becomes True once we have decided to sell; the sell then
        # repeats each row until it actually fills (ARB lock, no-trade day).
        wanting = False
        reason = ""
        decided_row = None  # the row whose close we decided on
        exit_idx = None
        for j in range(f + 1, last + 1):
            if not wanting:
                if exits[j - 1]:
                    wanting, reason, decided_row = True, "signal", j - 1
                elif j >= f + time_stop:
                    wanting, reason, decided_row = True, "time_stop", j - 1
            if not wanting or not traded[j]:
                continue  # holding on, or the market did not trade today
            if np.isnan(ref_close[j]):
                continue  # no reference close, treat like a no-trade day
            if open_t[j] <= rules.arb_price(ref_close[j], dates[j]):
                continue  # opens at the lower limit: no buyers, retry
            exit_idx, exit_price, exit_adj = j, open_t[j], adj_open[j]
            break

        if exit_idx is None:
            # Still holding at the last usable row: close at the last traded
            # close at or before it.
            exit_idx = last
            while not traded[exit_idx]:
                exit_idx -= 1
            exit_price, exit_adj = close_t[exit_idx], adj_close[exit_idx]
            decided_row = None
            never_trades_again = frame_last_traded <= last
            if (
                data_end is not None
                and never_trades_again
                and dates[frame_last_traded] < data_end
            ):
                reason = "forced_exit"  # delisted: market went on without it
            elif exit_idx == last or last < n - 1:
                reason = end_reason  # data end or fold boundary
            else:
                reason = "forced_exit"  # stopped trading before the data ended

        trades.append(
            Trade(
                ticker=ticker,
                entry_signal_date=dates[s],
                entry_date=dates[f],
                entry_price=entry_price,
                shares=shares,
                exit_signal_date=None if decided_row is None else dates[decided_row],
                exit_date=dates[exit_idx],
                exit_price=exit_price,
                exit_reason=reason,
                holding_days=exit_idx - f,
                gross_return=exit_adj / adj_open[f] - 1,
                net_return=(1 - rules.buy_fee(dates[f]))
                * (1 - rules.sell_fee(dates[exit_idx]))
                * exit_adj
                / adj_open[f]
                - 1,
                entry_idx=f,
                exit_idx=exit_idx,
            )
        )
        # The next entry decision can be made on the exit row's close at the
        # earliest; signals while we were holding are ignored.
        if reason == "forced_exit":
            break  # the stock never trades again: later signals cannot fill
        search_from = exit_idx

    return trades, skips
