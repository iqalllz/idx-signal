"""Run every portfolio: the digest and each rule, over two periods, against chance.

Each portfolio is replayed once with the best record first, and many times with the
same limits but a random choice. If the record says nothing about the next trade,
the first line lands somewhere in the middle of the others.
"""

import zlib
from collections.abc import Iterator
from datetime import date

import numpy as np
import pandas as pd

from idx_signal.backtest.strategies import STRATEGIES
from idx_signal.portfolio.choose import at_random, by_record, digest_trades, scores
from idx_signal.portfolio.simulate import (
    MAIN,
    Book,
    Limits,
    prepare,
    simulate,
    worst_fall,
)

DIGEST = "digest"
SINCE_2023 = "since_2023"  # the first test year of the backtest
SINCE_DIGEST = "since_digest"  # the first month the digest would have had a list
FIRST_DAY = date(2023, 1, 1)

# The amounts the owner can choose. Each is simulated: a small account cannot buy
# a lot of an expensive stock, so no amount is a scaled copy of another.
AMOUNTS = (10_000_000, 25_000_000, 50_000_000, 100_000_000, 250_000_000)
POSITIONS = (5, 10, 20)
NEW_PER_DAY = (1, 2, 5)

HELPS = "helps"
NOT_BETTER = "no better than random"
TOO_LITTLE = "too little history"
BEATEN_NEEDED = 0.99
KNOWN_TRADES = 5  # a stock with this many closed trades has a record
KNOWN_NEEDED = 0.5

RESULTS = [
    "portfolio",
    "period",
    "start_date",
    "end_date",
    "max_positions",
    "max_new_per_day",
    "is_main",
    "start_balance",
    "final_best",
    "worst_fall_best",
    "final_random_p5",
    "final_random_p50",
    "final_random_p95",
    "worst_fall_random_p5",
    "worst_fall_random_p50",
    "worst_fall_random_p95",
    "random_runs",
    "beaten_share",
    "trades_taken",
    "win_rate",
    "skipped_share",
    "invested_share",
    "known_share",
    "verdict",
    "final_ihsg",
    "worst_fall_ihsg",
]
DAILY = [
    "portfolio",
    "period",
    "start_balance",
    "date",
    "best",
    "random_p5",
    "random_p50",
    "random_p95",
    "ihsg",
]


def verdict(beaten_share: float, known_share: float) -> str:
    """Does picking by record help? `known_share`: buys of stocks with a record."""
    if known_share < KNOWN_NEEDED:
        return TOO_LITTLE
    return HELPS if beaten_share > BEATEN_NEEDED else NOT_BETTER


def _settings() -> Iterator[Limits]:
    """The main limits with every amount, then the other limits with the main one."""
    for amount in AMOUNTS:
        yield Limits(amount, MAIN.max_positions, MAIN.max_new_per_day)
    for positions in POSITIONS:
        for new in NEW_PER_DAY:
            if (positions, new) != (MAIN.max_positions, MAIN.max_new_per_day):
                yield Limits(MAIN.start, positions, new)


def _seed(portfolio: str, period: str, limits: Limits) -> int:
    """Its own random numbers per portfolio, period and limits.

    So a new rule never changes another one's result. The amount is left out: the
    five amounts then differ by the money only, not by luck.
    """
    name = f"{portfolio}|{period}|{limits.max_positions}|{limits.max_new_per_day}"
    return zlib.crc32(name.encode())


def _share(part: float, whole: float) -> float:
    return part / whole if whole else float("nan")


def _one_setting(
    book: Book, trades: pd.DataFrame, limits: Limits, seed: int, repeats: int
) -> tuple[dict, dict]:
    """Best record against `repeats` random choices: one results row, daily lines."""
    # Whole rupiah: the same trades added up in another order must count as equal.
    best = simulate(book, by_record(trades["score"], [seed, 0]), limits)
    best_line = best.balance.round()
    random_lines = np.array(
        [
            simulate(book, at_random(len(trades), [seed, run]), limits).balance
            for run in range(1, repeats + 1)
        ]
    ).round()
    finals = random_lines[:, -1]
    falls = [worst_fall(line, limits.start) for line in random_lines]

    bought = trades.iloc[best.taken]
    closed = bought[bought["exit_reason"] != "open_at_end"]
    beaten = float((finals < best_line[-1]).mean())
    known = float((bought["earlier"] >= KNOWN_TRADES).mean()) if len(bought) else 0.0
    row = {
        "max_positions": limits.max_positions,
        "max_new_per_day": limits.max_new_per_day,
        "is_main": limits == MAIN,
        "start_balance": limits.start,
        "final_best": best_line[-1],
        "worst_fall_best": worst_fall(best_line, limits.start),
        "random_runs": repeats,
        "beaten_share": beaten,
        "trades_taken": len(bought),
        "win_rate": _share(int((closed["net_return"] > 0).sum()), len(closed)),
        "skipped_share": _share(len(trades) - len(bought), len(trades)),
        "invested_share": best.invested_share,
        "known_share": known,
        "verdict": verdict(beaten, known),
    }
    lines = {"best": best_line}
    for p in (5, 50, 95):
        row[f"final_random_p{p}"] = np.percentile(finals, p)
        row[f"worst_fall_random_p{p}"] = np.percentile(falls, p)
        lines[f"random_p{p}"] = np.percentile(random_lines, p, axis=0)
    return row, lines


def _ihsg_growth(ihsg: pd.DataFrame, start: date) -> tuple[list[date], np.ndarray]:
    """The trading days from `start`, and what Rp1 in IHSG was worth on each.

    Bought at the last close before the start. A missing close (the newest one can
    arrive a day late) keeps the last known one.
    """
    ihsg = ihsg.sort_values("date")
    ihsg = ihsg.assign(adj_close=ihsg["adj_close"].ffill())
    before = ihsg[ihsg["date"] < start]
    during = ihsg[ihsg["date"] >= start]
    base = before["adj_close"].iloc[-1] if len(before) else ihsg["adj_close"].iloc[0]
    return list(during["date"]), (during["adj_close"] / base).to_numpy()


def run_portfolios(
    trades: pd.DataFrame,
    prices: dict[str, pd.DataFrame],
    ihsg: pd.DataFrame,
    rules,
    *,
    repeats: int = 1000,
    other_repeats: int = 100,
    strategies: list[str] | None = None,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """All portfolios as (results, daily), with the columns RESULTS and DAILY.

    Without `strategies`, every rule the backtest has trades of. A rule newer than the
    backtest is left out: its flat balance would look like a result.
    """
    if strategies is None:
        tested = set(trades["strategy"])
        strategies = [name for name in STRATEGIES if name in tested]
    # One fixed order, by day first: the random numbers of a day then depend neither
    # on the order of the input nor on any later trade.
    trades = trades[trades["strategy"].isin(strategies)].sort_values(
        ["entry_signal_date", "strategy", "ticker"], ignore_index=True
    )
    trades = trades.join(scores(trades, trades))
    sent, first_list = digest_trades(trades)

    portfolios = {name: trades[trades["strategy"] == name] for name in strategies}
    todo = [(name, SINCE_2023, FIRST_DAY) for name in strategies]
    if first_list is not None:
        portfolios[DIGEST] = sent
        todo += [(n, SINCE_DIGEST, first_list) for n in (DIGEST, *strategies)]

    results, daily = [], []
    for name, period, start in todo:
        days, growth = _ihsg_growth(ihsg, start)
        chosen = portfolios[name]
        chosen = chosen[chosen["entry_signal_date"] >= start].reset_index(drop=True)
        book = prepare(chosen, prices, days, rules)
        for limits in _settings():
            is_main_limits = (limits.max_positions, limits.max_new_per_day) == (
                MAIN.max_positions,
                MAIN.max_new_per_day,
            )
            row, lines = _one_setting(
                book,
                chosen,
                limits,
                _seed(name, period, limits),
                repeats if is_main_limits else other_repeats,
            )
            index_line = limits.start * growth
            results.append(
                {
                    "portfolio": name,
                    "period": period,
                    "start_date": start,
                    "end_date": days[-1],
                    **row,
                    "final_ihsg": index_line[-1],
                    "worst_fall_ihsg": worst_fall(index_line, limits.start),
                }
            )
            if is_main_limits:
                daily.append(
                    pd.DataFrame(
                        {
                            "portfolio": name,
                            "period": period,
                            "start_balance": limits.start,
                            "date": days,
                            **lines,
                            "ihsg": index_line,
                        }
                    )
                )
    return (
        pd.DataFrame(results, columns=RESULTS),
        pd.concat(daily, ignore_index=True)[DAILY],
    )
