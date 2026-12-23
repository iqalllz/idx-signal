"""Replay saved trades day by day with one balance and a limit on what you hold.

The backtest judges every trade alone, as if there were always money for the next
one. Here the money runs out, so on a crowded day only some signals are bought.
Which ones comes from outside, as a priority per trade; this module never judges.

One day:
1. Money and places from yesterday's sales become free. Not today's: the morning's
   orders are placed before a sale is certain.
2. Buy today's candidates, best priority first, until the day's limit, the number
   of positions or the cash is used up. Each buy gets an equal share of last
   night's balance, in whole lots, and at most 5% of the stock's normal daily
   trading (the backtest's own limit).
3. The closing balance is the cash plus every position at today's price.

Fees follow the backtest's formula: cash paid = shares x price, and money back =
cash paid x (1 + net_return), which holds both fees already.
"""

from collections import defaultdict
from dataclasses import dataclass
from datetime import date

import numpy as np
import pandas as pd

from idx_signal.config import BACKTEST_MAX_ADV_SHARE, LOT_SIZE


@dataclass(frozen=True)
class Limits:
    start: float = 100_000_000  # rupiah
    max_positions: int = 10
    max_new_per_day: int = 2


# How a saved trade ends without a sale. `forced_exit` is a stock that stopped
# trading: the backtest closes it at its last price because it knows that nothing
# follows. On the day itself nobody knew, so here the money stays stuck in it.
NEVER_SOLD = ("open_at_end", "forced_exit")

# The setting the result is judged on. Fixed before anything was run, so that the
# best-looking one cannot be picked afterwards.
MAIN = Limits()


@dataclass(frozen=True)
class Book:
    """The trades of one portfolio, prepared so that a replay is only arithmetic."""

    n_days: int
    entry: list[int]  # day number of the buy
    exit: list[int]  # day number of the sale; n_days when never sold
    ticker: list[str]
    lot_cost: list[float]
    max_spend: list[float]  # 5% of a normal day's trading, known at the signal
    net: list[float]
    # What Rp1 paid is worth at each close from the entry day on; on the exit day
    # it is the money back.
    path: list[np.ndarray]


@dataclass(frozen=True)
class Run:
    balance: np.ndarray  # at each day's close
    taken: np.ndarray  # row numbers of the trades bought, in buying order
    invested_share: float  # average share of the balance that was not cash


def prepare(
    trades: pd.DataFrame, prices: dict[str, pd.DataFrame], days: list[date], rules
) -> Book:
    """`trades` has the columns of backtest.trades; its row i is trade i here."""
    day_number = {day: i for i, day in enumerate(days)}
    n = len(days)
    book = Book(n, [], [], [], [], [], [], [])
    closes: dict[str, np.ndarray] = {}
    by_date: dict[str, pd.DataFrame] = {}
    for t in trades.itertuples():
        if t.ticker not in by_date:
            by_date[t.ticker] = prices[t.ticker].set_index("date")
            # A day without a price row, or without a close, keeps the last price.
            closes[t.ticker] = (
                by_date[t.ticker]["adj_close"]
                .ffill()
                .reindex(days, method="ffill")
                .to_numpy()
            )
        stock = by_date[t.ticker]
        first = day_number[t.entry_date]
        never_sold = t.exit_reason in NEVER_SOLD
        last = n if never_sold else day_number[t.exit_date]
        held = closes[t.ticker][first:last] / stock.at[t.entry_date, "adj_open"]
        held = held * (1 - rules.buy_fee(t.entry_date))
        adv = stock["adv20"].get(t.entry_signal_date, float("nan"))
        book.entry.append(first)
        book.exit.append(last)
        book.ticker.append(t.ticker)
        book.lot_cost.append(t.entry_price * LOT_SIZE)
        book.max_spend.append(0.0 if np.isnan(adv) else BACKTEST_MAX_ADV_SHARE * adv)
        book.net.append(t.net_return)
        book.path.append(held if never_sold else np.append(held, 1 + t.net_return))
    return book


def simulate(book: Book, priority: np.ndarray, limits: Limits = MAIN) -> Run:
    """One replay. On each day the trade with the lowest `priority` is bought first."""
    candidates = defaultdict(list)
    for i in np.argsort(priority, kind="stable").tolist():
        candidates[book.entry[i]].append(i)

    n = book.n_days
    balance = np.empty(n)
    # All holdings at each close, including the money from that day's sales. A buy
    # writes its whole future at once, which is much faster than valuing every
    # position every day; nothing reads a day before the loop gets there.
    worth = np.zeros(n)
    freed = np.zeros(n + 1)  # sale money that becomes cash on this day
    cash = last_balance = float(limits.start)
    held: dict[str, int] = {}  # ticker -> day of its sale
    taken: list[int] = []
    not_cash = 0.0
    for day in range(n):
        cash += freed[day]
        if held:
            held = {t: sale for t, sale in held.items() if sale >= day}
        stake = last_balance / limits.max_positions
        bought = 0
        for i in candidates.get(day, ()):
            if bought == limits.max_new_per_day or len(held) == limits.max_positions:
                break
            if book.ticker[i] in held:
                continue
            lots = int(min(stake, cash, book.max_spend[i]) // book.lot_cost[i])
            if lots == 0:
                continue  # one lot is too much: try the next stock
            paid = lots * book.lot_cost[i]
            cash -= paid
            worth[day : day + len(book.path[i])] += paid * book.path[i]
            if book.exit[i] < n:
                freed[book.exit[i] + 1] += paid * (1 + book.net[i])
            held[book.ticker[i]] = book.exit[i]
            taken.append(i)
            bought += 1
        balance[day] = last_balance = cash + worth[day]
        if last_balance > 0:
            not_cash += worth[day] / last_balance
    return Run(balance, np.array(taken, dtype=int), not_cash / n if n else 0.0)


def worst_fall(balance: np.ndarray, start: float) -> float:
    """The deepest fall from a peak, as a fraction (-0.5 = halved); 0 if it never fell.

    The starting money counts as the first peak, so losing from day one shows.
    """
    line = np.concatenate([[start], balance])
    return float((line / np.maximum.accumulate(line) - 1).min())
