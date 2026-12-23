"""Which trades a portfolio may take, and in which order, without hindsight.

Two questions, both answered only with trades that were closed before the day:

- What did the digest have on its list? Today's list was picked with everything
  known today, so replaying the past with it would grade it on the exam that
  picked it. Here the list is rebuilt on the 1st of every month.
- Which stock had the best record? One lucky trade is not a record, so the average
  is pulled towards the rule's own average until there are enough trades.
"""

from datetime import date

import numpy as np
import pandas as pd

from idx_signal.backtest.strategies import STRATEGIES
from idx_signal.backtest.walkforward import qualify

# The rule's average counts as this many extra trades in every stock's record.
AVERAGE_WEIGHT = 5


def list_on(trades: pd.DataFrame, day: date) -> set[tuple[str, str]]:
    """The (strategy, ticker) pairs the digest would have had on `day`."""
    known = trades[trades["exit_date"] < day]
    if known.empty:
        return set()
    pairs = qualify(known)
    pairs = pairs[pairs["pair_qualified"] & pairs["strategy_qualified"]]
    return {
        (p.strategy, p.ticker)
        for p in pairs.itertuples()
        if not STRATEGIES[p.strategy].on_trial
    }


def digest_trades(trades: pd.DataFrame) -> tuple[pd.DataFrame, date | None]:
    """The trades the digest would have sent, and the first month it had a list.

    A signal belongs to the list made on the 1st of its month.
    """
    months = trades["entry_signal_date"].map(lambda day: day.replace(day=1))
    lists = {month: list_on(trades, month) for month in sorted(months.unique())}
    sent = [
        (t.strategy, t.ticker) in lists[month]
        for t, month in zip(trades.itertuples(), months, strict=True)
    ]
    first = next((month for month, pairs in lists.items() if pairs), None)
    return trades[np.array(sent, dtype=bool)], first


def _known_before(
    exits: np.ndarray, results: np.ndarray, days: np.ndarray
) -> tuple[np.ndarray, np.ndarray]:
    """How many trades were closed before each day, and the sum of their results.

    `exits` is sorted, and `results` is in the same order.
    """
    totals = np.concatenate([[0.0], np.cumsum(results)])
    count = np.searchsorted(exits, days, side="left")
    return count, totals[count]


def scores(candidates: pd.DataFrame, history: pd.DataFrame) -> pd.DataFrame:
    """Per candidate: `score`, and `earlier` = closed trades of that pair until then.

    score = (sum of the pair's results + 5 x the rule's average) / (trades + 5)
    A stock without trades gets the rule's average; without any trade of the rule
    every score is 0.
    """
    history = history[history["exit_reason"] != "open_at_end"]
    history = history.sort_values("exit_date", kind="stable")
    # Converted once for all: doing it per stock took most of the time.
    exits = history["exit_date"].to_numpy(dtype="datetime64[D]")
    results = history["net_return"].to_numpy(dtype=float)
    days = candidates["entry_signal_date"].to_numpy(dtype="datetime64[D]")
    # Row numbers per group, in order, so every group stays sorted by exit date.
    of_rule = history.groupby("strategy").indices
    of_pair = history.groupby(["strategy", "ticker"]).indices
    nothing = np.array([], dtype=int)

    score = np.zeros(len(candidates))
    earlier = np.zeros(len(candidates), dtype=int)
    average = np.zeros(len(candidates))
    for strategy, rows in candidates.groupby("strategy").indices.items():
        known = of_rule.get(strategy, nothing)
        count, total = _known_before(exits[known], results[known], days[rows])
        average[rows] = total / np.maximum(count, 1)  # 0 while nothing is closed
    for pair, rows in candidates.groupby(["strategy", "ticker"]).indices.items():
        known = of_pair.get(pair, nothing)
        n, own = _known_before(exits[known], results[known], days[rows])
        score[rows] = (own + AVERAGE_WEIGHT * average[rows]) / (n + AVERAGE_WEIGHT)
        earlier[rows] = n
    return pd.DataFrame({"score": score, "earlier": earlier}, index=candidates.index)


def by_record(score: pd.Series, seed: list[int]) -> np.ndarray:
    """Priorities for simulate(): the highest score first, ties in random order."""
    ties = np.random.default_rng(seed).random(len(score))
    priority = np.empty(len(score))
    priority[np.lexsort((ties, -score.to_numpy()))] = np.arange(len(score))
    return priority


def at_random(n: int, seed: list[int]) -> np.ndarray:
    """Priorities for simulate(): any order is as likely as any other."""
    return np.random.default_rng(seed).random(n)
