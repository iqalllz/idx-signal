"""Chance baseline: how many strategy x stock pairs would "qualify" by luck?

With ~900 stocks, some pairs will pass the qualification test (>= 15 trades,
mean net return > 0) even for a strategy with no edge at all. To show how
many, we keep everything about a pair's out-of-sample trades except WHEN they
happened:

1. Each out-of-sample trade (not "open_at_end") gets a random fill day in the
   same test years, keeping its realised holding length in trading rows.
2. The random trades go through the real engine, so they meet the same fill
   rules: ARA no-fill, liquidity, whole lots, no-trade days, one position at a
   time.
3. The same pair test is applied to the random trades.

This is repeated 20 times with fixed seeds 0..19 (numpy default_rng(seed)),
so the numbers are reproducible. If the real strategy has about as many
qualifying pairs as the random version, its qualifiers are probably luck.
"""

from datetime import date

import numpy as np
import pandas as pd

from idx_signal.backtest.engine import Trade, simulate
from idx_signal.backtest.rules import Rules
from idx_signal.backtest.walkforward import qualify, with_python_dates


def random_entries(
    prices: pd.DataFrame,
    holdings: list[int],
    years: list[int],
    rng: np.random.Generator,
) -> list[tuple[int, int]]:
    """Draw a random fill row for each holding length; return sorted (row, holding).

    A fill row must be dated in one of `years`, have a signal row before it
    (row >= 1) and leave room to exit inside the data (row + holding <= last
    row). A holding length with no such row (the stock does not trade long
    enough) is dropped.
    """
    year = pd.to_datetime(prices["date"]).dt.year.to_numpy()
    rows = np.flatnonzero(np.isin(year, years))
    rows = rows[rows >= 1]
    last = len(prices) - 1
    draws = []
    for h in holdings:
        # A forced exit can close on the fill day itself (holding 0); a random
        # trade must be held at least one row to have an exit decision.
        h = max(int(h), 1)
        candidates = rows[rows + h <= last]
        if len(candidates):
            draws.append((int(rng.choice(candidates)), h))
    return sorted(draws)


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

    One position at a time: a draw whose signal comes before the previous
    kept draw's planned exit is dropped, as the engine ignores signals while
    holding. Dropping it here (not leaving it to the engine) matters because
    its exit flag would otherwise cut another trade short. The kept draws do
    not overlap, so every exit flag falls inside its own trade's window.
    """
    n = len(prices)
    entries = np.zeros(n, dtype=bool)
    exits = np.zeros(n, dtype=bool)
    previous_exit = -1
    for fill, holding in draws:
        signal = fill - 1
        if signal < previous_exit:
            continue  # still holding the previous random trade
        entries[signal] = True
        exits[fill + holding - 1] = True
        previous_exit = fill + holding
    # The exit flags do the selling; the time stop must never fire first.
    trades, _ = simulate(prices, entries, exits, rules, time_stop=n, data_end=data_end)
    return trades


def chance_baseline(
    trades: pd.DataFrame,
    prices: dict[str, pd.DataFrame],
    rules: Rules,
    repeats: int = 20,
    *,
    data_end: date,
) -> pd.DataFrame:
    """Pairs qualifying by chance, per strategy and repeat (seed = repeat)."""
    prices = with_python_dates(prices)
    closed = trades[trades["exit_reason"] != "open_at_end"]
    # "The same test years": the out-of-sample years of that strategy.
    years = {
        s: sorted({int(f) for f in group["fold"] if f != "live"})
        for s, group in trades.groupby("strategy")
    }
    # Fixed order (strategy, ticker, trade) so a seed always draws the same.
    pairs = sorted(
        (strategy, ticker, sorted(group["holding_days"]))
        for (strategy, ticker), group in closed.groupby(["strategy", "ticker"])
    )

    rows = []
    for repeat in range(repeats):
        rng = np.random.default_rng(repeat)
        random_rows = []
        for strategy, ticker, holdings in pairs:
            frame = prices[ticker]
            draws = random_entries(frame, holdings, years[strategy], rng)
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
        for strategy in sorted(years):
            rows.append(
                {
                    "strategy": strategy,
                    "repeat": repeat,
                    "pairs_qualified": int(qualified.get(strategy, 0)),
                }
            )
    return pd.DataFrame(rows, columns=["strategy", "repeat", "pairs_qualified"])
