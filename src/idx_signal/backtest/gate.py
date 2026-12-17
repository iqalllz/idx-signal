"""The rule gate: may a whole rule be trusted enough to be tried live?

The older test (walkforward.qualify) judges each strategy x stock pair on its
own. With ~900 stocks that mostly rewards rules that trade a lot, and a pair's
good record says little about its next year. The gate judges the rule over all
stocks together instead.

Two averages are used side by side:
- mean: every trade counts the same.
- day mean: average the trades of each signal day first, then the days. One
  evening with 55 signals counts as one day, because nobody can buy 55 stocks
  at once. A rule whose profit sits on a few crowded days has a good mean and a
  poor day mean.

A rule passes when all of these hold, on closed out-of-sample trades:
1. At least 3 of the last 4 test years are positive: mean and day mean both
   above zero. A year is judged only with at least 30 closed trades.
2. Both averages over all years are above zero.
3. Both are above the best of the random-date repeats (baseline.py).

The thresholds were fixed on 2026-12-17, before any live result. Loosening them
because a rule just misses would defeat the point.
"""

import pandas as pd

from idx_signal.backtest.strategies import STRATEGIES, Strategy

MIN_YEAR_TRADES = 30  # closed trades a test year needs to be judged
YEARS_JUDGED = 4  # only the last four test years count
MIN_POSITIVE_YEARS = 3
BUSY_DAYS = 10  # busiest_days_share: how much sits on this many signal days

GATE_COLUMNS = [
    "strategy",
    "on_trial",
    "trades",
    "signal_days",
    "win_rate",
    "mean_net",
    "day_mean_net",
    "years_judged",
    "years_positive",
    "random_high_mean_net",
    "random_high_day_mean_net",
    "busiest_days_share",
    "passes",
    "fail_reason",
]


def day_mean(trades: pd.DataFrame) -> float:
    """Mean over signal days of each day's mean net return; NaN without trades."""
    return float(trades.groupby("entry_signal_date")["net_return"].mean().mean())


def rule_gate(
    trades: pd.DataFrame,
    baseline: pd.DataFrame,
    strategies: dict[str, type[Strategy]] = STRATEGIES,
) -> pd.DataFrame:
    """One row per strategy (GATE_COLUMNS), also for one that never traded."""
    # Positions still open at the end of the data have no real result yet.
    closed = trades[trades["exit_reason"] != "open_at_end"]
    # The last test years of the run, not of the rule: a rule that was idle for
    # a year must not get an older, perhaps better, year instead.
    years = sorted(int(fold) for fold in closed["fold"].unique())[-YEARS_JUDGED:]
    rows = []
    for name, cls in strategies.items():
        mine = closed[closed["strategy"] == name]
        luck = baseline[baseline["strategy"] == name]
        rows.append(
            {"strategy": name, "on_trial": cls.on_trial, **_judge(mine, luck, years)}
        )
    return pd.DataFrame(rows, columns=GATE_COLUMNS)


def _judge(mine: pd.DataFrame, luck: pd.DataFrame, years: list[int]) -> dict:
    """The numbers and the verdict for one rule's closed trades."""
    judged = positive = 0
    for year in years:
        of_year = mine[mine["fold"] == str(year)]
        if len(of_year) < MIN_YEAR_TRADES:
            continue
        judged += 1
        positive += of_year["net_return"].mean() > 0 and day_mean(of_year) > 0

    per_day = mine["entry_signal_date"].value_counts()
    numbers = {
        "trades": len(mine),
        "signal_days": len(per_day),
        "win_rate": (mine["net_return"] > 0).mean() if len(mine) else float("nan"),
        "mean_net": mine["net_return"].mean(),
        "day_mean_net": day_mean(mine),
        "years_judged": judged,
        "years_positive": positive,
        "random_high_mean_net": luck["mean_net"].max(),
        "random_high_day_mean_net": luck["day_mean_net"].max(),
        "busiest_days_share": (
            per_day.head(BUSY_DAYS).sum() / len(mine) if len(mine) else float("nan")
        ),
    }
    reason = _fail_reason(numbers)
    return {**numbers, "passes": reason is None, "fail_reason": reason}


def _fail_reason(n: dict) -> str | None:
    """The first condition that fails, in words; None when the rule passes.

    Every comparison with NaN is False, so a missing number never passes.
    """
    need = MIN_POSITIVE_YEARS
    if n["years_judged"] < need:
        return (
            f"only {n['years_judged']} test years have {MIN_YEAR_TRADES} trades, "
            f"needs {need}"
        )
    if n["years_positive"] < need:
        return (
            f"made money in {n['years_positive']} of {n['years_judged']} years, "
            f"needs {need}"
        )
    if not (n["mean_net"] > 0 and n["day_mean_net"] > 0):
        return "average trade or average day not above zero"
    if not (
        n["mean_net"] > n["random_high_mean_net"]
        and n["day_mean_net"] > n["random_high_day_mean_net"]
    ):
        return "not better than random dates"
    return None
