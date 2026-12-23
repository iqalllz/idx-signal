"""The Portfolio page: what limited money would have become."""

import common
import queries
import rules

from .convert import day_text, number

DIGEST = "digest"
MAIN_AMOUNT = 100_000_000
DIGEST_WHAT = (
    "The signals the digest would have sent. Its list of stocks is made again on the"
    " 1st of every month, from what was known on that day."
)


def _outcome(row) -> dict:
    """One amount of money under the main limits."""
    return {
        "money": int(row.start_balance),
        "became": number(row.final_best),
        "worst_fall": number(row.worst_fall_best),
        "ihsg": number(row.final_ihsg),
        "ihsg_worst_fall": number(row.worst_fall_ihsg),
        "random": number(row.final_random_p50),
        "runs": int(row.random_runs),
        "beaten": round(row.beaten_share * row.random_runs)
        if not common.is_missing(row.beaten_share)
        else None,
        "verdict": row.verdict,
        "bought": int(row.trades_taken),
        "win_rate": number(row.win_rate),
        "skipped": number(row.skipped_share),
    }


def _period(rows, name: str, main) -> dict:
    mine = rows[rows["period"] == name]
    usual = mine[
        (mine["max_positions"] == main.max_positions)
        & (mine["max_new_per_day"] == main.max_new_per_day)
    ].sort_values("start_balance")
    limits = mine[mine["start_balance"] == MAIN_AMOUNT]
    return {
        "id": name,
        "start": day_text(mine["start_date"].iloc[0]),
        "end": day_text(mine["end_date"].iloc[0]),
        "amounts": [_outcome(row) for row in usual.itertuples()],
        "limits": [
            {
                "stocks": int(row.max_positions),
                "per_day": int(row.max_new_per_day),
                "became": number(row.final_best),
                "main": common.is_true(row.is_main),
            }
            for row in limits.sort_values(
                ["max_positions", "max_new_per_day"]
            ).itertuples()
        ],
    }


def page(con) -> dict:
    """All results. `portfolios` is empty until the simulation has run."""
    results = queries.portfolio_results(con)
    if results.empty:
        return {"portfolios": []}
    main = next(results[results["is_main"]].itertuples())
    gate = queries.rule_gate(con)
    on_trial = set(gate.loc[gate["on_trial"].fillna(False).astype(bool), "strategy"])

    def title(name: str) -> str:
        return rules.DIGEST_NAME if name == DIGEST else rules.name(name)

    portfolios = []
    for name in sorted(
        set(results["portfolio"]), key=lambda n: (n != DIGEST, title(n))
    ):
        rows = results[results["portfolio"] == name]
        periods = rows.sort_values("start_date")["period"].drop_duplicates()
        portfolios.append(
            {
                "id": name,
                "name": title(name),
                "what": DIGEST_WHAT if name == DIGEST else rules.WHAT.get(name, ""),
                # Chosen after seeing these years, so it looks better than it is.
                "on_trial": name in on_trial,
                "periods": [_period(rows, period, main) for period in periods],
            }
        )
    return {
        "max_stocks": int(main.max_positions),
        "max_per_day": int(main.max_new_per_day),
        "main_money": MAIN_AMOUNT,
        "portfolios": portfolios,
    }


def balances(con, portfolio: str, period: str, money: int) -> dict:
    """One portfolio day by day, in million rupiah: the lines of the chart."""
    daily = queries.portfolio_daily(con, portfolio, period, money)

    def millions(column: str) -> list:
        # Two decimals are ten thousand rupiah: finer than the chart can show.
        return [
            None if common.is_missing(value) else round(value / 1e6, 3)
            for value in daily[column]
        ]

    return {
        "days": [day_text(day) for day in daily["date"]],
        "best": millions("best"),
        "low": millions("random_p5"),
        "high": millions("random_p95"),
        "ihsg": millions("ihsg"),
    }
