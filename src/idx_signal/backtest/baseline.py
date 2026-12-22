"""Chance baseline: how many strategy x stock pairs would "qualify" by luck?

With ~900 stocks, some pairs will pass the qualification test (>= 15 trades,
mean net return > 0) even for a strategy with no edge at all. To show how
many, we keep everything about a pair's out-of-sample trades except WHEN they
happened:

1. Each out-of-sample trade (not "open_at_end") gets a random fill day in the
   same test years, keeping its realised holding length in trading rows.
   "The same test years" = the run's whole out-of-sample window, from
   1 January of the first test fold to the end of the data. It is one window
   for every strategy, the same rule fct_strategy_performance uses.
2. The random trades are placed so they never overlap (one position at a
   time), so every real trade gets a random twin. They then go through the
   real engine and meet the same fill rules: ARA no-fill, liquidity, whole
   lots, no-trade days. Only those rules may drop a random trade.
3. The same pair test is applied to the random trades.

This is repeated 20 times with fixed seeds 0..19 (numpy default_rng(seed)),
so the numbers are reproducible. If the real strategy has about as many
qualifying pairs as the random version, its qualifiers are probably luck.
"""

from datetime import date

import numpy as np
import pandas as pd

from idx_signal.backtest.engine import Trade, simulate
from idx_signal.backtest.gate import day_mean
from idx_signal.backtest.rules import Rules
from idx_signal.backtest.strategies import STRATEGIES
from idx_signal.backtest.walkforward import as_date, ensure_python_dates, qualify

# Runs behind the rule gate. 1,000 make the 99th percentile steady: with 20 runs the
# best one depended so much on the draw that the same rule could pass or fail.
GATE_REPEATS = 1000


def random_entries(
    prices: pd.DataFrame,
    holdings: list[int],
    window_start: date,
    rng: np.random.Generator,
) -> list[tuple[int, int]]:
    """Place one random, non-overlapping trade per holding length.

    Returns (fill row, holding) pairs sorted by fill row. Fill rows are dated
    on or after `window_start`, and every trade exits inside the data.

    How: a trade with holding h occupies a block of h + 1 rows, from its
    signal row (fill - 1) to the row before its exit; the next trade's signal
    may come on the exit row at the earliest (that is when the engine is free
    again). The blocks are put in a random order, and the rows not covered by
    any block ("free rows") are spread as random gaps before, between and
    after them. Every placement without overlap is possible.
    """
    dates = list(prices["date"])
    last = len(dates) - 1
    first_fill = next((i for i, d in enumerate(dates) if d >= window_start), None)
    if first_fill is None:
        return []  # the stock has no rows in the window
    first_signal = max(first_fill - 1, 0)
    # A forced exit can close on the fill day itself (holding 0); a random
    # trade must be held at least one row to have an exit decision.
    lengths = sorted(max(int(h), 1) for h in holdings)
    # Rows available to blocks: first_signal .. last - 1 (the exit row of the
    # last block must still exist).
    room = last - first_signal
    # If the stock's window is too short for every trade, drop the longest
    # holds first: that keeps as many trades as possible.
    while lengths and sum(h + 1 for h in lengths) > room:
        lengths.pop()
    if not lengths:
        return []
    order = rng.permutation(len(lengths))
    blocks = [lengths[i] for i in order]
    free = room - sum(h + 1 for h in blocks)
    # Sorted random cut points in 0..free give the gaps: block i starts after
    # gaps[i] free rows in total have been used up.
    gaps = np.sort(rng.integers(0, free + 1, size=len(blocks)))
    draws = []
    used = 0  # rows taken by earlier blocks
    for gap, h in zip(gaps, blocks):
        signal = first_signal + int(gap) + used
        draws.append((signal + 1, h))
        used += h + 1
    return draws


def simulate_random(
    prices: pd.DataFrame,
    draws: list[tuple[int, int]],
    rules: Rules,
    *,
    data_end: date,
) -> list[Trade]:
    """Trade the drawn (fill row, holding) pairs through the engine.

    Each draw becomes an entry signal on the row before its fill and an exit
    signal on the row before its planned exit, so the engine sells at the
    open `holding` rows after buying (later if an ARB lock or no-trade day
    delays the sale, exactly as for real trades).

    Draws must not overlap: an overlapping draw's exit flag could cut another
    trade short. random_entries never produces overlaps.
    """
    n = len(prices)
    entries = np.zeros(n, dtype=bool)
    exits = np.zeros(n, dtype=bool)
    previous_exit = -1
    for fill, holding in sorted(draws):
        signal = fill - 1
        if signal < previous_exit:
            raise ValueError(f"random trades overlap at row {fill}")
        entries[signal] = True
        exits[fill + holding - 1] = True
        previous_exit = fill + holding
    # The exit flags do the selling; the time stop must never fire first.
    trades, _ = simulate(prices, entries, exits, rules, time_stop=n, data_end=data_end)
    return trades


def _draw_order(strategy: str) -> tuple[bool, str]:
    """Sort key: rules on trial last, then by name.

    All rules of a repeat share one random generator, so a rule drawn earlier
    changes the numbers of every rule after it. With trial rules last, trying one
    out leaves the luck of the rules that are live exactly as it was.
    """
    cls = STRATEGIES.get(strategy)
    return (cls is not None and cls.on_trial, strategy)


def chance_baseline(
    trades: pd.DataFrame,
    prices: dict[str, pd.DataFrame],
    rules: Rules,
    repeats: int = 20,
    *,
    data_end: date,
    first_test_year: int,
) -> pd.DataFrame:
    """Pairs qualifying by chance, per strategy and repeat (seed = repeat).

    `first_test_year` is the first numeric fold of the run (see
    walkforward.first_test_year): the window starts on 1 January of it for
    every strategy, even one that only began trading in a later fold.
    """
    data_end = as_date(data_end)
    prices = ensure_python_dates(prices)
    closed = trades[trades["exit_reason"] != "open_at_end"]
    window_start = date(first_test_year, 1, 1)
    strategies = sorted(trades["strategy"].unique(), key=_draw_order)
    # Fixed order (strategy, ticker, holdings) so a seed always draws the same.
    pairs = sorted(
        (
            (strategy, ticker, sorted(group["holding_days"]))
            for (strategy, ticker), group in closed.groupby(["strategy", "ticker"])
        ),
        key=lambda pair: (_draw_order(pair[0]), *pair[1:]),
    )

    rows = []
    for repeat in range(repeats):
        rng = np.random.default_rng(repeat)
        random_rows = []
        for strategy, ticker, holdings in pairs:
            frame = prices[ticker]
            draws = random_entries(frame, holdings, window_start, rng)
            for t in simulate_random(frame, draws, rules, data_end=data_end):
                random_rows.append(
                    {
                        "strategy": strategy,
                        "ticker": ticker,
                        "net_return": t.net_return,
                        "exit_reason": t.exit_reason,
                    }
                )
        random_trades = pd.DataFrame(
            random_rows, columns=["strategy", "ticker", "net_return", "exit_reason"]
        )
        qualified = qualify(random_trades).groupby("strategy")["pair_qualified"].sum()
        for strategy in strategies:
            rows.append(
                {
                    "strategy": strategy,
                    "repeat": repeat,
                    "pairs_qualified": int(qualified.get(strategy, 0)),
                }
            )
    return pd.DataFrame(rows, columns=["strategy", "repeat", "pairs_qualified"])


def random_averages(
    trades: pd.DataFrame,
    prices: dict[str, pd.DataFrame],
    rules: Rules,
    strategy: str,
    repeats: int = GATE_REPEATS,
    *,
    data_end: date,
    first_test_year: int,
) -> pd.DataFrame:
    """The two averages of one rule when its trades fall on random dates.

    One row per run (seed = run number): mean_net per trade, and day_mean_net
    per signal day. NaN when no random trade could be filled. The rule gate asks
    whether the real averages are above nearly all of these.

    The random trades are those of chance_baseline (same stocks, same holding
    lengths, same fill rules). The random numbers are not shared with any other
    rule, so adding or dropping a rule cannot change this one's verdict.
    """
    data_end = as_date(data_end)
    mine = trades[
        (trades["strategy"] == strategy) & (trades["exit_reason"] != "open_at_end")
    ]
    pairs = [
        (ticker, sorted(group["holding_days"]))
        for ticker, group in mine.groupby("ticker", sort=True)
    ]
    frames = ensure_python_dates({ticker: prices[ticker] for ticker, _ in pairs})
    window_start = date(first_test_year, 1, 1)
    rows = []
    for repeat in range(repeats):
        rng = np.random.default_rng(repeat)
        drawn = [
            (t.entry_signal_date, t.net_return)
            for ticker, holdings in pairs
            for t in simulate_random(
                frames[ticker],
                random_entries(frames[ticker], holdings, window_start, rng),
                rules,
                data_end=data_end,
            )
            if t.exit_reason != "open_at_end"  # no real result
        ]
        run = pd.DataFrame(drawn, columns=["entry_signal_date", "net_return"])
        rows.append((float(run["net_return"].mean()), day_mean(run)))
    return pd.DataFrame(rows, columns=["mean_net", "day_mean_net"])
